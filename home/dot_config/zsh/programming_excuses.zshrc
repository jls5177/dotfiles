# Print a programming excuse on each new shell
excuse() {
  if [ "$(uname -s)" = "Darwin" ]; then
    alias shuf=gshuf
  fi
  local generator="$HOME/.config/programmingexcuses/programmingexcuses"
  if [[ -x "$generator" ]] && command -v cowsay >/dev/null 2>&1; then
    "$generator" | cowsay
  fi
}

excuse
