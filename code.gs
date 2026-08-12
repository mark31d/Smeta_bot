/**
 * Apps Script backend для Telegram-бота "Смета".
 *
 * Рассчитан именно под структуру таблицы, которую собрал Claude:
 * лист "Смета", заголовки в строке 5, 60 готовых строк с формулами
 * (строки 6-65), ИТОГО в строке 66. Столбцы:
 *   A № | B Внутренние работы | C Цена за ед. | D Кол-во | E Всего (формула)
 *   F Внутренняя работа (сводка) | G Сумма (формула)
 *   H, I — скрытые формулы-помощники (не трогаем)
 *
 * Бот НЕ считает "Всего" сам — просто вписывает название/цену/кол-во
 * в первую свободную строку, а формулы в таблице всё пересчитывают сами.
 * Удаление — очищает название/цену/кол-во нужной строки. Редактирование —
 * перезаписывает их новыми значениями. Формулы в самой таблице пересчитают
 * остальное сами.
 *
 * Установка: Расширения → Apps Script → вставить этот код вместо Code.gs →
 * Развернуть → Новое развёртывание → Веб-приложение (Execute as: Me,
 * Who has access: Anyone) → скопировать URL — это SHEET_API_URL для бота.
 * При каждом обновлении кода: Развернуть → Управление развёртываниями →
 * значок карандаша → Версия "Новая версия" → Развернуть (URL не меняется).
 */

var SHEET_NAME = 'Смета';
var FIRST_DATA_ROW = 6;
var LAST_DATA_ROW = 65;
var TOTAL_ROW = 66;
var COL_NUM = 1, COL_NAME = 2, COL_PRICE = 3, COL_QTY = 4, COL_TOTAL = 5;

function getSheet() {
  var sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(SHEET_NAME);
  if (!sheet) {
    throw new Error('Лист "' + SHEET_NAME + '" не найден');
  }
  return sheet;
}

function doGet(e) {
  var action = (e.parameter && e.parameter.action) || 'list';
  if (action === 'list') {
    return jsonResponse(getData());
  }
  return jsonResponse({ error: 'unknown action' });
}

function doPost(e) {
  var body = {};
  try {
    body = JSON.parse(e.postData.contents);
  } catch (err) {
    return jsonResponse({ error: 'bad request' });
  }

  if (body.action === 'add') {
    var addResult = addRow(body.name, Number(body.price), Number(body.qty));
    if (addResult && addResult.error) {
      return jsonResponse(addResult);
    }
    return jsonResponse(getData());
  }

  if (body.action === 'delete') {
    var delResult = deleteRow(Number(body.index));
    if (delResult && delResult.error) {
      return jsonResponse(delResult);
    }
    return jsonResponse(getData());
  }

  if (body.action === 'edit') {
    var editResult = editRow(Number(body.index), body.name, Number(body.price), Number(body.qty));
    if (editResult && editResult.error) {
      return jsonResponse(editResult);
    }
    return jsonResponse(getData());
  }

  return jsonResponse({ error: 'unknown action' });
}

function findFirstEmptyRow(sheet) {
  var names = sheet.getRange(FIRST_DATA_ROW, COL_NAME, LAST_DATA_ROW - FIRST_DATA_ROW + 1, 1).getValues();
  for (var i = 0; i < names.length; i++) {
    if (!names[i][0]) {
      return FIRST_DATA_ROW + i;
    }
  }
  return -1;
}

/**
 * index — порядковый номер позиции в списке (как в /list), то есть номер
 * среди непустых строк, а не номер строки на листе. Возвращает номер строки
 * на листе или -1, если такой позиции нет.
 */
function findRowByIndex(sheet, index) {
  if (!index || index < 1) return -1;
  var names = sheet.getRange(FIRST_DATA_ROW, COL_NAME, LAST_DATA_ROW - FIRST_DATA_ROW + 1, 1).getValues();
  var count = 0;
  for (var i = 0; i < names.length; i++) {
    if (names[i][0]) {
      count++;
      if (count === index) {
        return FIRST_DATA_ROW + i;
      }
    }
  }
  return -1;
}

function addRow(name, price, qty) {
  var sheet = getSheet();
  var row = findFirstEmptyRow(sheet);
  if (row === -1) {
    return { error: 'Таблица заполнена (60 позиций). Добавьте строки в самой таблице перед ИТОГО.' };
  }
  sheet.getRange(row, COL_NAME).setValue(name);
  sheet.getRange(row, COL_PRICE).setValue(price);
  sheet.getRange(row, COL_QTY).setValue(qty);
  SpreadsheetApp.flush(); // пересчитать формулы прежде чем читать их обратно
  return { ok: true, row: row };
}

function deleteRow(index) {
  if (!index || index < 1) {
    return { error: 'Укажите номер позиции, например: /delete 2' };
  }
  var sheet = getSheet();
  var row = findRowByIndex(sheet, index);
  if (row === -1) {
    return { error: 'Позиция №' + index + ' не найдена. Посмотрите актуальные номера через /list.' };
  }
  sheet.getRange(row, COL_NAME, 1, 3).clearContent(); // очищает название, цену, кол-во
  SpreadsheetApp.flush();
  return { ok: true };
}

function editRow(index, name, price, qty) {
  if (!index || index < 1) {
    return { error: 'Укажите номер позиции, например: /edit 2 плита 100 50' };
  }
  var sheet = getSheet();
  var row = findRowByIndex(sheet, index);
  if (row === -1) {
    return { error: 'Позиция №' + index + ' не найдена. Посмотрите актуальные номера через /list.' };
  }
  sheet.getRange(row, COL_NAME).setValue(name);
  sheet.getRange(row, COL_PRICE).setValue(price);
  sheet.getRange(row, COL_QTY).setValue(qty);
  SpreadsheetApp.flush();
  return { ok: true };
}

function getData() {
  var sheet = getSheet();
  var range = sheet.getRange(FIRST_DATA_ROW, COL_NUM, LAST_DATA_ROW - FIRST_DATA_ROW + 1, COL_TOTAL);
  var values = range.getValues();
  var items = [];

  for (var i = 0; i < values.length; i++) {
    var row = values[i];
    var name = row[COL_NAME - 1];
    if (!name) continue;
    var price = Number(row[COL_PRICE - 1]) || 0;
    var qty = Number(row[COL_QTY - 1]) || 0;
    var total = Number(row[COL_TOTAL - 1]) || price * qty;
    items.push({ name: name, price: price, qty: qty, total: total });
  }

  var grandTotal = Number(sheet.getRange(TOTAL_ROW, COL_TOTAL).getValue()) || 0;

  return {
    items: items,
    total: grandTotal,
    url: SpreadsheetApp.getActiveSpreadsheet().getUrl(),
  };
}

function jsonResponse(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}
