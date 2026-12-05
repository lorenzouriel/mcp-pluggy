# statements

Where `ofx_transactions` looks for OFX and QFX files, and the only directory on
this machine it can read. Put a statement exported from your bank here and call
the tool with no arguments to see it listed.

`*.ofx` and `*.qfx` are gitignored: an OFX export is a full transaction history.
Nothing in here is committed except this file.

To read from somewhere else instead, set `statements_dir:` in
`config/config.yml`, or `PLUGGY_MCP_STATEMENTS` in the environment. Whichever
directory is configured is the whole of the fence: a name that climbs out of it,
and any extension other than `.ofx` or `.qfx`, is refused.
