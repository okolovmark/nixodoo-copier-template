{
    description = "nixodoo-tools: what a developer runs beside a generated project, one profile for every project on the machine";

    # nix profile add github:okolovmark/nixodoo-copier-template#nixodoo-tools
    # A generated project's own flake (template/flake.nix.jinja) carries Odoo and what it runs.
    inputs = {
        nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";
        # Claude Code releases most days; nixos-26.05 keeps the version it branched with
        claude-code.url = "github:sadjow/claude-code-nix";
    };

    outputs = { self, nixpkgs, claude-code }:
        let
            systems = [ "x86_64-linux" "aarch64-linux" ];
            forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f system nixpkgs.legacyPackages.${system});

            # entire's own release archives (static Go builds), as checksums.txt of the release lists them
            entireVersion = "0.11.5";
            entireArchives = {
                x86_64-linux = { arch = "amd64"; hash = "sha256-wgR2xLqWibGAD+jVkGAXkuK288idA6lSgNiEhAKdfro="; };
                aarch64-linux = { arch = "arm64"; hash = "sha256-vNO0mX7x7RkdOMbZhYbPSx6vzOEdmtup4G7GcLsdvfI="; };
            };
        in
        {
            packages = forAllSystems (system: pkgs:
                let
                    lib = pkgs.lib;
                    wrapped = name: script: pkgs.runCommand name { nativeBuildInputs = [ pkgs.makeWrapper ]; } script;
                in
                rec {
                    # uv and uvx; uv writes uv.lock, so everyone who commits one locks with this version
                    uv = pkgs.uv;

                    # copier, with this uv first on PATH for its tasks' uv lock
                    copier = (wrapped "copier-${pkgs.copier.version}" ''
                        makeWrapper ${pkgs.copier}/bin/copier $out/bin/copier \
                            --prefix PATH : ${lib.makeBinPath [ uv ]}
                    '').overrideAttrs { meta.mainProgram = "copier"; };

                    # SSL_CERT_DIR: under NODE_USE_SYSTEM_CA=1 npm prints "Cannot open directory
                    # <openssl>/etc/ssl/certs" on every run, a directory not in the store.
                    # NO_UPDATE_NOTIFIER: npm's version is this pin's.
                    node = wrapped "node-${pkgs.nodejs.version}" ''
                        for tool in node npm npx; do
                            makeWrapper ${pkgs.nodejs}/bin/$tool $out/bin/$tool \
                                --set-default SSL_CERT_DIR ${pkgs.cacert}/etc/ssl/certs \
                                --set-default NO_UPDATE_NOTIFIER 1
                        done
                    '';

                    gh = pkgs.gh;
                    pre-commit = pkgs.pre-commit;
                    ccze = pkgs.ccze;
                    claude = claude-code.packages.${system}.default;

                    entire = pkgs.stdenvNoCC.mkDerivation {
                        pname = "entire";
                        version = entireVersion;
                        src = pkgs.fetchurl {
                            url = "https://github.com/entireio/cli/releases/download/v${entireVersion}/entire_linux_${entireArchives.${system}.arch}.tar.gz";
                            inherit (entireArchives.${system}) hash;
                        };
                        sourceRoot = ".";
                        nativeBuildInputs = [ pkgs.installShellFiles ];
                        installPhase = ''
                            install -Dm755 -t $out/bin entire git-remote-entire
                            installShellCompletion --bash completions/entire.bash \
                                --zsh completions/entire.zsh --fish completions/entire.fish
                        '';
                        meta.mainProgram = "entire";
                    };

                    nixodoo-tools = pkgs.buildEnv {
                        name = "nixodoo-tools";
                        paths = [ uv copier node gh pre-commit ccze claude entire ];
                        pathsToLink = [ "/bin" "/share/man" "/share/bash-completion" "/share/zsh" "/share/fish" ];
                    };

                    # nix run github:okolovmark/nixodoo-copier-template -- copy --trust gh:okolovmark/nixodoo-copier-template <dir>
                    default = copier;
                });
        };
}
