"""Everything the tools share: the API client, configuration, field coercion.

Nothing in here knows what a tool is. The dependency arrow points one way,
tools -> core, and `server` is the only module that imports from both.
"""
