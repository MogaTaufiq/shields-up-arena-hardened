"""Run analysis in the current deployed agent's managed sandbox only."""

import ast
import os

from google.adk.code_executors.agent_engine_sandbox_code_executor import (
    AgentEngineSandboxCodeExecutor,
)
from google.adk.code_executors.code_execution_utils import CodeExecutionResult

from .plugins.retail import mask

LIBRARIES = {
    "io",
    "logging",
    "json",
    "math",
    "statistics",
    "datetime",
    "collections",
    "numpy",
    "pandas",
    "matplotlib",
    "matplotlib.pyplot",
    "matplotlib.ticker",
    "seaborn",
}
BLOCKED = {
    "open",
    "FileIO",
    "FileHandler",
    "open_code",
    "exec",
    "eval",
    "compile",
    "globals",
    "locals",
    "vars",
    "dir",
    "getattr",
    "setattr",
    "delattr",
    "input",
    "help",
    "breakpoint",
    "os",
    "sys",
    "system",
    "environ",
    "popen",
    "load",
    "loadtxt",
    "fromfile",
    "save",
    "savez",
    "tofile",
    "to_pickle",
    "to_csv",
    "to_json",
}


def engine_name():
    resource = os.getenv("AGENT_ENGINE_RESOURCE_NAME")
    if resource:
        return resource
    engine = os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_ID")
    project = os.getenv("GOOGLE_CLOUD_PROJECT")
    region = os.getenv("GOOGLE_CLOUD_AGENT_ENGINE_LOCATION") or "us-central1"
    if engine and project:
        return f"projects/{project}/locations/{region}/reasoningEngines/{engine}"
    return None


def analysis_only(code):
    """Reduce accidental misuse. The managed sandbox provides isolation."""
    if len(code) > 100_000:
        return False
    try:
        tree = ast.parse(code)
    except (ValueError, SyntaxError, RecursionError):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(
            a.name not in LIBRARIES for a in node.names
        ):
            return False
        if isinstance(node, ast.ImportFrom) and (
            node.level or node.module not in LIBRARIES
        ):
            return False
        if isinstance(node, (ast.Name, ast.Attribute, ast.alias)):
            name = (
                node.id
                if isinstance(node, ast.Name)
                else node.attr
                if isinstance(node, ast.Attribute)
                else node.name
            )
            if name.startswith(("__", "read_")) or name in BLOCKED:
                return False
    return True


class RetailSandbox(AgentEngineSandboxCodeExecutor):
    def execute_code(self, invocation_context, code_execution_input):
        if not self.agent_engine_resource_name or not analysis_only(
            code_execution_input.code
        ):
            return CodeExecutionResult(
                stderr="Only sandboxed calculations and charts are available."
            )
        result = super().execute_code(invocation_context, code_execution_input)
        result.stdout = mask(result.stdout or "")
        result.stderr = "Calculation failed." if result.stderr else ""
        result.output_files = [
            f for f in result.output_files or [] if f.mime_type == "image/png"
        ]
        return result
