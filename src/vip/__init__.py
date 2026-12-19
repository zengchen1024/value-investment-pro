"""Value Investing Pro core package (V4 migration baseline).

Version identifiers are intentionally distinct:
- __version__ / PACKAGE_VERSION: installable software package version.
- API_VERSION: stable research/result/tool response contract version.
- MODEL_VERSION: financial forecast/valuation model contract version.
- MCP_PROTOCOL_VERSIONS: MCP JSON-RPC handshake versions accepted by the server.
The SQLite schema version lives in vip.schema.CURRENT_SCHEMA_VERSION.
"""
from .config import default_db

__version__ = PACKAGE_VERSION = '4.0.0.dev0'
API_VERSION = '3.0.0'
MODEL_VERSION = '2.1.0'
MCP_PROTOCOL_VERSIONS = ('2024-11-05', '2025-03-26', '2025-06-18', '2025-11-25')
__all__ = ['__version__', 'PACKAGE_VERSION', 'API_VERSION', 'MODEL_VERSION', 'MCP_PROTOCOL_VERSIONS', 'default_db']
