// Convert the common engine's Bot API payload to Telegram node parameters.
const response = $input.first().json;
if (!Array.isArray(response.messages)) throw new Error('Invalid engine response');
return response.messages.map(message => {
  if (!Number.isSafeInteger(message.chat_id) || typeof message.text !== 'string') {
    throw new Error('Invalid outgoing message');
  }
  const rows = message.reply_markup?.inline_keyboard ?? [];
  return { json: {
    chat_id: message.chat_id,
    // Telegram node uses HTML: escape all user/model content before delivery.
    text: message.text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'),
    has_buttons: rows.length > 0,
    keyboard: { rows: rows.map(row => ({ row: { buttons: row.map(button => ({
      text: button.text, additionalFields: { callback_data: button.callback_data },
    })) } })) },
  } };
});
