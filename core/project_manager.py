from pathlib import Path
from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.task_queue import Options


class ProjectInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,62}$")
    name: str = Field(min_length=1, max_length=160)
    path: str
    base_branch: str = "main"
    enabled: bool = True
    options: Options = Field(default_factory=Options)
    commands: list[list[str]] = Field(default_factory=list, max_length=30)

    @field_validator("commands")
    @classmethod
    def commands_are_argv(cls, commands):
        for argv in commands:
            if not argv or not all(item and "\x00" not in item for item in argv):
                raise ValueError("Validation commands must be nonempty arrays of arguments")
            executable = Path(argv[0])
            if executable.suffix.lower() in {".bat", ".cmd", ".ps1"}:
                raise ValueError("Use a native executable for validation, for example node or python")
        return commands

    async def columns(self, git):
        if not Path(self.path).is_absolute() or self.path.startswith(("\\\\", "//")):
            raise ValueError("Enter an absolute path on a local drive")
        path = await git.inspect(self.path, self.base_branch)
        await git.preflight(path)
        opts = self.options.model_dump(exclude_none=True)
        return {**self.model_dump(exclude={"commands", "options"}), "path": str(path),
                "config": {**opts, "commands": self.commands}}
