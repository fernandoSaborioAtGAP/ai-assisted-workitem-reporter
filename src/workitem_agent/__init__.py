"""Work Item Agent — AI-powered Azure DevOps work item reporter."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__: str = version("workitem-agent")
except PackageNotFoundError:
    __version__ = "0.0.0.dev"
