#!/usr/bin/env bash
# One-time setup of the offline Wikipedia on the Dell.
#   bash wiki_setup.sh venv                      # only the Python part (python-libzim)
#   bash wiki_setup.sh get <ZIM_URL>             # download the ZIM into ~/zim (resumable)
#   bash wiki_setup.sh probe <file.zim>          # info + 15 sample questions
# The download can take a while: run it inside  nohup bash wiki_setup.sh get <URL> > ~/zim_download.log 2>&1 &
# and watch it with  tail -f ~/zim_download.log
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
ZIM_DIR=${ZIM_DIR:-$HOME/zim}
VENV=${VENV:-$HOME/wikivenv}
cmd=${1:-help}
case "$cmd" in
  venv)
    sudo apt-get install -y python3-venv curl >/dev/null
    [ -x "$VENV/bin/python" ] || python3 -m venv "$VENV"
    "$VENV/bin/pip" install -q -U pip libzim
    "$VENV/bin/python" -c "import libzim.reader, libzim.suggestion; print('python-libzim OK')"
    ;;
  get)
    url=${2:?usage: wiki_setup.sh get <ZIM_URL>}
    mkdir -p "$ZIM_DIR"
    avail_gb=$(df -BG --output=avail "$ZIM_DIR" | tail -1 | tr -dc '0-9')
    echo "free disk: ${avail_gb} GB"
    [ "$avail_gb" -ge 40 ] || { echo "less than 40 GB free; stop here"; exit 1; }
    f="$ZIM_DIR/$(basename "${url%%\?*}")"
    curl -L -C - --fail --retry 5 --retry-delay 10 -o "$f" "$url"
    ls -lh "$f"
    ;;
  probe)
    z=${2:?usage: wiki_setup.sh probe <file.zim>}
    "$VENV/bin/python" "$HERE/becky_wiki.py" --zim "$z" --info --probe
    ;;
  *) sed -n 2,8p "$0" ;;
esac
