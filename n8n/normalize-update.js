// Code node: Run Once for All Items. Telegram messages are data, never code.
const input = $input.first().json;
const update = input.body ?? input;
if (!Number.isSafeInteger(update.update_id)) throw new Error('Invalid update_id');
return [{ json: { update: {
  update_id: update.update_id,
  ...(update.message ? { message: update.message } : {}),
  ...(update.callback_query ? { callback_query: update.callback_query } : {}),
} } }];
