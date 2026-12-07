"""One module per MCP tool, each a fetch half and a render half.

A tool module may import its siblings for their row types -- `bills` and
`search` both build on `accounts` -- but never imports `server`.
"""
