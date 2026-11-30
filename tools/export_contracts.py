"""Regenerate importable n8n workflow and LLM schemas from the implementation."""
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from study import llm, prompts

def write(path, value):
    (ROOT / path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

for name in ("SUMMARY", "QUIZ", "GRADE", "WEAK"):
    write(f"schemas/{name.lower()}.schema.json", getattr(llm, name + "_SCHEMA"))
write("schemas/prompts.json", {name.lower(): getattr(prompts, name) for name in ("SYSTEM", "SUMMARY", "QUIZ", "GRADE", "WEAK")})
nodes = [
    {"id": "local-webhook", "name": "Local Telegram Updates", "type": "n8n-nodes-base.webhook", "typeVersion": 2, "position": [0, 0], "webhookId": "study-local", "parameters": {"httpMethod": "POST", "path": "study-local", "authentication": "headerAuth", "responseMode": "lastNode", "responseData": "allEntries", "options": {}}},
    {"id": "normalize", "name": "Normalize Update", "type": "n8n-nodes-base.code", "typeVersion": 2, "position": [230, 0], "parameters": {"jsCode": (ROOT / "n8n/normalize-update.js").read_text(encoding="utf-8")}},
    {"id": "engine", "name": "Process Study Turn", "type": "n8n-nodes-base.httpRequest", "typeVersion": 4.2, "position": [460, 0], "parameters": {"method": "POST", "url": "http://127.0.0.1:8765/api/automation/turn", "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth", "sendBody": True, "specifyBody": "json", "jsonBody": "={{ JSON.stringify($json) }}", "options": {"timeout": 600000}}},
    {"id": "expand", "name": "Expand Messages", "type": "n8n-nodes-base.code", "typeVersion": 2, "position": [690, 0], "parameters": {"jsCode": (ROOT / "n8n/expand-messages.js").read_text(encoding="utf-8")}},
    {"id": "send", "name": "Send Telegram Message", "type": "n8n-nodes-base.telegram", "typeVersion": 1.2, "position": [920, 0], "parameters": {"resource": "message", "operation": "sendMessage", "chatId": "={{ $json.chat_id }}", "text": "={{ $json.text }}", "replyMarkup": "={{ $json.has_buttons ? 'inlineKeyboard' : 'none' }}", "inlineKeyboard": "={{ $json.keyboard }}", "additionalFields": {"parse_mode": "HTML", "appendAttribution": False}}},
]
connections = {nodes[i]["name"]: {"main": [[{"node": nodes[i + 1]["name"], "type": "main", "index": 0}]]} for i in range(len(nodes) - 1)}
write("n8n/study-assistant-local.json", {"name": "Study Assistant — local Telegram MVP", "nodes": nodes, "connections": connections, "active": False, "settings": {"executionOrder": "v1", "saveDataSuccessExecution": "none", "saveDataErrorExecution": "none", "saveManualExecutions": False}, "pinData": {}, "tags": []})
print("Exported 4 JSON schemas, prompts, and n8n workflow.")
