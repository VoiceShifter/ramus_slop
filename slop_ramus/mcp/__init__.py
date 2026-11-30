"""slop_ramus.mcp: the live MCP server bound to the running editor.

The editor hosts a loopback Streamable-HTTP endpoint (``live.py`` +
``transport.py``) so an LLM agent can read and edit the model the user has
open: revision-checked mutations, undoable commands, resources and a prompt.
"""
