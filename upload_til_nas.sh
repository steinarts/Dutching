#!/bin/bash

NAS="//192.168.1.102/top"
NAS_USER="backup-user"
NAS_PASS="Eta_Backup"
LOCAL_FILE="$HOME/Nedlastinger/paradise.2025.s02e07.mkv"
REMOTE_DIR="serier"
FILENAME=$(basename "$LOCAL_FILE")

if [ ! -f "$LOCAL_FILE" ]; then
    echo "FEIL: Finner ikke filen $LOCAL_FILE"
    exit 1
fi

echo "Laster opp $FILENAME til $NAS/$REMOTE_DIR ..."

smbclient "$NAS" -U "$NAS_USER%$NAS_PASS" -c "cd $REMOTE_DIR; put $LOCAL_FILE $FILENAME"

if [ $? -eq 0 ]; then
    echo "OK: $FILENAME lastet opp."
else
    echo "FEIL: Opplasting feilet."
    exit 1
fi
