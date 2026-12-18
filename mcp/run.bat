@echo off
rem MCP server (stdio) for CASC Unpacker — point your MCP client at this file.
"python.exe" "%~dp0server.py" %*
