const fs = require('node:fs');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const workflow = JSON.parse(fs.readFileSync('n8n/study-assistant-local.json', 'utf8'));
const names = new Set(workflow.nodes.map(n=>n.name));
assert.equal(names.size, 5);
for(const [name, edges] of Object.entries(workflow.connections)) {
  assert(names.has(name));
  for(const route of edges.main.flat()) assert(names.has(route.node));
}
function run(filename,value) {
  const code=fs.readFileSync(filename,'utf8');
  return vm.runInNewContext(`(function(){${code}\n})()`,{$input:{first:()=>({json:value})}});
}
const event={update_id:123,message:{text:'/start',chat:{id:42,type:'private'},from:{id:42}}};
assert.equal(run('n8n/normalize-update.js',{body:event})[0].json.update.update_id,123);
assert.throws(()=>run('n8n/normalize-update.js',{body:{update_id:'bad'}}));
const outgoing=run('n8n/expand-messages.js',{messages:[{chat_id:42,text:'<script>&x',reply_markup:{inline_keyboard:[[{text:'Начать тест',callback_data:'sid:quiz'}]]}}]})[0].json;
assert.equal(outgoing.text,'&lt;script&gt;&amp;x');
assert.equal(outgoing.keyboard.rows[0].row.buttons[0].additionalFields.callback_data,'sid:quiz');
assert.equal(run('n8n/expand-messages.js',{messages:[]}).length,0);
assert.throws(()=>run('n8n/expand-messages.js',{messages:[{chat_id:'bad',text:'x'}]}));
for(const name of ['summary','quiz','grade','weak']) assert.equal(JSON.parse(fs.readFileSync(`schemas/${name}.schema.json`,'utf8')).type,'object');
console.log('n8n JSON, Code nodes, HTML escaping and 4 schemas: passed. Live n8n not tested.');
