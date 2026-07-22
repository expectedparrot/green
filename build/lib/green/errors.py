from __future__ import annotations


class GreenError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        context: dict | None = None,
        hint: str = "",
        exit_code: int = 1,
    ):
        self.code = code
        self.message = message
        self.context = context or {}
        self.hint = hint
        self.exit_code = exit_code
        super().__init__(message)


class NoProject(GreenError):
    def __init__(self, cwd: str):
        super().__init__(
            "NO_PROJECT",
            f"No .green project found from {cwd}.",
            {"cwd": cwd},
            "Run `green init` first, or pass `--project-dir <dir>`.",
            1,
        )


class NotFound(GreenError):
    def __init__(self, kind: str, name: str):
        super().__init__(
            "NOT_FOUND",
            f"{kind} not found: {name}",
            {"kind": kind, "name": name},
            f"Run `green status` to inspect current project state.",
            1,
        )


class AlreadyExists(GreenError):
    def __init__(self, kind: str, name: str):
        super().__init__(
            "ALREADY_EXISTS",
            f"{kind} already exists: {name}",
            {"kind": kind, "name": name},
            "Choose a new name or delete the existing resource with explicit user approval.",
            2,
        )


class ValidationFailed(GreenError):
    def __init__(self, message: str, context: dict | None = None, hint: str = ""):
        super().__init__("VALIDATION_FAILED", message, context, hint, 2)


class InvalidInput(GreenError):
    def __init__(self, message: str, context: dict | None = None, hint: str = ""):
        super().__init__("INVALID_INPUT", message, context, hint, 1)


class IOErrorGreen(GreenError):
    def __init__(self, message: str, context: dict | None = None):
        super().__init__("IO_ERROR", message, context, "Check filesystem permissions and paths.", 5)
