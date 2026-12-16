"""供模型结构化响应复用的 JSON Schema 定义。"""

TEXT = {"type": "string"}
TEXT_ARRAY = {"type": "array", "items": TEXT}


def object_schema(properties: dict) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
