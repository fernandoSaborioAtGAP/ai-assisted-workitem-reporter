"""PBI Agent — AI-powered Azure DevOps PBI reporter."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__: str = version("pbi-agent")
except PackageNotFoundError:
    __version__ = "0.0.0.dev"
