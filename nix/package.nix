{
  lib,
  stdenvNoCC,
  makeWrapper,
  bash,
  python3,
  coreutils,
  util-linux,
  gnused,
  gawk,
  gnugrep,
  jq,
  ripgrep,
  git,
  tmux,
}:

let
  hivePython = python3.withPackages (p: [ p.markdown-it-py ]);
in
stdenvNoCC.mkDerivation {
  pname = "agentic-hive";
  version = "0.1.0";

  src = lib.fileset.toSource {
    root = ../.;
    fileset = lib.fileset.unions [
      ../bin
      ../share
    ];
  };

  nativeBuildInputs = [ makeWrapper ];
  buildInputs = [
    bash
    hivePython
  ];

  installPhase = ''
    runHook preInstall
    install -Dm755 -t $out/bin bin/hive bin/hive-hook bin/hive-launch bin/hive-dash bin/hive-web bin/hive-attach bin/hive-statusline bin/hive-member bin/hive-session bin/hive-assistant
    install -Dm644 -t $out/share/agentic-hive share/member-instruction.md share/assistant-instruction.md share/dashboard.html share/xterm.js share/xterm.css share/hive-icon.svg share/favicon.ico share/apple-touch-icon.png share/hive-icon-192.png share/hive-icon-512.png share/hive_members.py share/hive_config.py share/hive_devlogs.py share/hive_runtime.py share/hive_messages.py share/hive_prompt.py share/hive_inspect.py share/hive_projects.py
    install -Dm644 share/guidance/product-design.md $out/share/agentic-hive/guidance/product-design.md
    install -Dm644 share/guidance/devlogs.md $out/share/agentic-hive/guidance/devlogs.md
    install -Dm644 -t $out/share/agentic-hive/opencode/agentic-hive share/opencode/agentic-hive/index.js share/opencode/agentic-hive/package.json
    install -Dm644 -t $out/share/agentic-hive/omp/agentic-hive share/omp/agentic-hive/index.js
    install -Dm644 -t $out/share/agentic-hive/antigravity/agentic-hive share/antigravity/agentic-hive/plugin.json share/antigravity/agentic-hive/hooks.json share/antigravity/agentic-hive/hook.sh
    patchShebangs $out/bin
    for f in $out/bin/*; do
      wrapProgram "$f" \
        --prefix PATH : "$out/bin:${
          lib.makeBinPath [
            hivePython
            coreutils
            util-linux
            gnused
            gawk
            gnugrep
            jq
            ripgrep
            git
            tmux
          ]
        }" \
        --set HIVE_SHARE "$out/share/agentic-hive"
    done
    runHook postInstall
  '';

  doInstallCheck = true;
  installCheckPhase = ''
    runHook preInstallCheck
    ${bash}/bin/bash ${../test/package.sh} "$out/bin"
    PYTHONPATH="$out/share/agentic-hive" ${hivePython}/bin/python3 -c 'import hive_devlogs; assert "<strong>works</strong>" in hive_devlogs.render("/tmp", "test/check", "**works**")'
    runHook postInstallCheck
  '';

  meta = {
    description = "Agentic Hive Core: a shared Unix habitat for persistent coding agents";
    mainProgram = "hive";
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
  };
}
