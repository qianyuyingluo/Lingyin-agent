from __future__ import annotations


EXECUTE_PYTHON_TOOL = {
    "type": "function",
    "function": {
        "name": "execute_python",
        "description": (
            "Execute Python for real data processing and generation of downloadable files. "
            "Read only listed inputs and write user-facing files under outputs/."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "Complete Python source code to execute in the current sandbox workspace.",
                }
            },
            "required": ["code"],
            "additionalProperties": False,
        },
    },
}
