@echo off
setlocal
set ELECTRON_RUN_AS_NODE=
set NODE_OPTIONS=
set "BRIDGE=%~dp0bridge.py"
if defined FREEHAND_BRIDGE_PYTHON (
  "%FREEHAND_BRIDGE_PYTHON%" "%BRIDGE%" %*
) else (
  py -3 "%BRIDGE%" %*
)
