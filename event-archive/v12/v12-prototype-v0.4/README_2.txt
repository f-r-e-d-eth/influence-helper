V12 v0.4 bootstrap patch

Install onto EXISTING v0.4 directory (NOT a new version directory):
  cd /home/iu/Influence-Mainnet/influence-helper/event-archive/v12/v12-prototype-v0.4
  unzip -o /path/to/v12-v0.4-bootstrap-patch.zip v12.sh v12_sync_indexes.js README.txt

Then execute ./v12.sh rebuild (destructive for V12 DB and V12 artifacts only).
The original V8 importer is copied and safely adapted at runtime; original remains unchanged.
Do not use ./v12.sh resume until bootstrap succeeds and initial checkpoint exists.
