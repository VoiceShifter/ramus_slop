"""slop_ramus.mcp: Model Context Protocol server exposing IDEF0 diagram tools.

Runs as a stdio JSON-RPC 2.0 process (``python -m slop_ramus.mcp.server``)
so an LLM agent can create, inspect, edit, and export IDEF0 diagrams.

The server module is imported lazily (not at package import time) so that
``python -m slop_ramus.mcp.server`` does not double-execute it.
"""
