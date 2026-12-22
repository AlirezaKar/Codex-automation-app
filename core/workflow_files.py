from pathlib import Path

import yaml


def read_workflow_file(filename):
    path = Path(filename).resolve(strict=True)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    parent = path.parent.parent if path.parent.name == "workflows" else path.parent
    steps = []
    for step in data["steps"]:
        prompt = step.get("prompt")
        if "prompt_file" in step:
            prompt_path = (parent / step["prompt_file"]).resolve(strict=True)
            if not prompt_path.is_relative_to(parent):
                raise ValueError("Prompt files must be inside the workflow directory tree")
            prompt = prompt_path.read_text(encoding="utf-8")
        steps.append({"name": step["name"], "prompt": prompt})
    return {"name": data["name"], "project_id": data["project_id"], "steps": steps,
            "commands": data.get("commands", data.get("validation", {}).get("commands", []))}
