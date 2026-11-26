"""LLM tools, MCP server and OpenRouter agent (ARCHITECTURE 16)."""

from taas.llm.drive import DRIVE_TOOLS, DriveParams, llm_drive
from taas.llm.mcp_server import build_mcp, install_mcp
from taas.llm.openrouter import (
    LLM_TOPICS,
    ChatLoop,
    ChatMessage,
    ChatResult,
    LlmError,
    LlmMessage,
    LlmUnavailable,
    OpenRouterClient,
)
from taas.llm.routes import build_llm_router
from taas.llm.service import TOPICS, LlmService, LlmStatus, PlanResult, Proposal, ProposalUpdated
from taas.llm.tools import TOOLS, ToolDef, tool, tools_for

__all__ = [
    "DRIVE_TOOLS",
    "LLM_TOPICS",
    "TOOLS",
    "TOPICS",
    "ChatLoop",
    "ChatMessage",
    "ChatResult",
    "DriveParams",
    "LlmError",
    "LlmMessage",
    "LlmService",
    "LlmStatus",
    "LlmUnavailable",
    "OpenRouterClient",
    "PlanResult",
    "Proposal",
    "ProposalUpdated",
    "ToolDef",
    "build_llm_router",
    "build_mcp",
    "install_mcp",
    "llm_drive",
    "tool",
    "tools_for",
]
