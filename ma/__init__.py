"""Ma AI Assistant — a Jarvis-like personal assistant."""
from .brain import Assistant, Reply
from .config import Settings
from .memory import Memory

__version__ = "2.1.0"
__all__ = ["Assistant", "Reply", "Settings", "Memory", "__version__"]
