# Homebrew's pipx installs its own completions. Elsewhere, use argcomplete if it is available.
if (( ! $+functions[_pipx] )) && command -v pipx >/dev/null 2>&1 &&
    command -v register-python-argcomplete >/dev/null 2>&1; then
  eval "$(register-python-argcomplete pipx)"
fi

#eval "$(_PYMCTP_COMPLETE=zsh_source pymctp)"
