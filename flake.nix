{
    description = "nixodoo-tools: what a developer runs beside a generated project, one profile for every project on the machine";

    # nix profile add github:okolovmark/nixodoo-copier-template#nixodoo-tools
    # nix profile add github:okolovmark/nixodoo-copier-template#session-browser   (worktree envs)
    # session-browser-voice: built by wt-browser.sh record, never added by hand
    # A generated project's own flake (template/flake.nix.jinja) carries Odoo and what it runs.
    inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

    outputs = { self, nixpkgs }:
        let
            systems = [ "x86_64-linux" "aarch64-linux" ];
            forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f system nixpkgs.legacyPackages.${system});

            # entire's own release archives (static Go builds), as checksums.txt of the release lists them
            entireVersion = "0.13.6";
            entireArchives = {
                x86_64-linux = { arch = "amd64"; hash = "sha256-F4AT7X346XhKEs7zOz+JJ/HXmUisVmrcd7PPF3hwhj0="; };
                aarch64-linux = { arch = "arm64"; hash = "sha256-UgH7v8zSPvv9k4Gu9Ie5eUMtT0psHmY1aEJLIt86uew="; };
            };

            # The session browser a generated project's worktree-env/scripts/wt-browser.sh drives,
            # and Mailpit, the mailbox every session env on the machine sends its mail to
            # (wt-start.sh runs it as the user unit mailpit.service).
            #
            # playwright-cli at the versions nix/playwright-cli/package-lock.json pins, each
            # tarball fetched by the lock's own integrity hash. The packages are plain JavaScript
            # with no install step, so they are unpacked where the lock places them and run by
            # this pin's node. To move the pin: edit package.json, `npm install
            # --package-lock-only --ignore-scripts` beside it.
            playwrightCliLock = builtins.fromJSON (builtins.readFile ./nix/playwright-cli/package-lock.json);

            # The ffmpeg Playwright records a screencast with: its own static build (WebM only),
            # looked up as <PLAYWRIGHT_BROWSERS_PATH>/ffmpeg-<revision>/. The revision is the one
            # playwright-core's browsers.json names: a lock bump that changes it needs the new
            # directory name and hashes here. No browser comes from this path: sessions drive
            # the system's Chrome.
            playwrightFfmpegRevision = "1013";
            playwrightFfmpegBuilds = {
                x86_64-linux = {
                    file = "ffmpeg-linux";
                    hash = "sha256-7phkNNFY90+12cX/EJICbO7bY/Mk/pC1volGCSa3tnk=";
                };
                aarch64-linux = {
                    file = "ffmpeg-linux-arm64";
                    hash = "sha256-RXNg6AOn2NX49/Xs9WKy0zj2tPf4YznQwxk4pFHoh4s=";
                };
            };

            browserFor = system: pkgs:
                let lib = pkgs.lib;
                in rec {
                    # Empty on a system without a build above: wt-browser.sh then reports that
                    # recording is unavailable, and browsing still works.
                    playwrightBrowsers =
                        let build = playwrightFfmpegBuilds.${system} or null;
                        in pkgs.runCommand "playwright-browsers" { nativeBuildInputs = [ pkgs.unzip ]; } (
                            "mkdir -p $out\n"
                            + lib.optionalString (build != null) ''
                                dir=$out/ffmpeg-${playwrightFfmpegRevision}
                                mkdir -p $dir
                                unzip -q ${pkgs.fetchurl {
                                    url = "https://cdn.playwright.dev/dbazure/download/playwright/builds/ffmpeg/${playwrightFfmpegRevision}/${build.file}.zip";
                                    hash = build.hash;
                                }} -d $dir
                                chmod +x $dir/ffmpeg-linux
                                touch $dir/INSTALLATION_COMPLETE
                            ''
                        );

                    playwrightCli = pkgs.stdenv.mkDerivation {
                        pname = "playwright-cli";
                        version = playwrightCliLock.packages."node_modules/@playwright/cli".version;
                        dontUnpack = true;
                        nativeBuildInputs = [ pkgs.makeWrapper ];
                        installPhase = ''
                            mkdir -p $out/bin
                        ''
                        + lib.concatStrings (lib.mapAttrsToList
                            (path: package: lib.optionalString (path != "") ''
                                mkdir -p $out/lib/${lib.escapeShellArg path}
                                tar -xzf ${pkgs.fetchurl { url = package.resolved; hash = package.integrity; }} \
                                    -C $out/lib/${lib.escapeShellArg path} --strip-components=1
                            '')
                            playwrightCliLock.packages)
                        + ''
                            # NO_UPDATE_NOTIFIER: the version is this pin's, so no daily `npm view`
                            # and no "update available" notice asking for an npm install.
                            # SSL_CERT_DIR: under NODE_USE_SYSTEM_CA=1 this node prints "Cannot open
                            # directory <openssl>/etc/ssl/certs" on every start, as its OpenSSL's
                            # default directory is not in the store.
                            makeWrapper ${pkgs.nodejs}/bin/node $out/bin/playwright-cli \
                                --add-flags $out/lib/node_modules/@playwright/cli/playwright-cli.js \
                                --set-default PLAYWRIGHT_BROWSERS_PATH ${playwrightBrowsers} \
                                --set-default NO_UPDATE_NOTIFIER 1 \
                                --set-default SSL_CERT_DIR ${pkgs.cacert}/etc/ssl/certs
                        '';
                    };

                    # The pinned playwright-cli on PATH, and what wt-browser.sh alone reads: ffmpeg
                    # for the demo's WebM -> mp4 and the directory Playwright's own recording ffmpeg
                    # sits in. node and ffmpeg stay off PATH, where they would clash with the
                    # developer's own (the tools profile's node; a system ffmpeg with screen
                    # capture, which the headless build lacks).
                    session-browser = (pkgs.runCommand "session-browser-${playwrightCli.version}" { } ''
                        mkdir -p $out/bin $out/libexec/wt-browser $out/share
                        ln -s ${playwrightCli}/bin/playwright-cli $out/bin/playwright-cli
                        ln -s ${pkgs.ffmpeg-headless}/bin/ffmpeg $out/libexec/wt-browser/ffmpeg
                        ln -s ${pkgs.ffmpeg-headless}/bin/ffprobe $out/libexec/wt-browser/ffprobe
                        ln -s ${pkgs.mailpit}/bin/mailpit $out/libexec/wt-browser/mailpit
                        ln -s ${playwrightBrowsers} $out/share/ms-playwright
                    '').overrideAttrs { meta.mainProgram = "playwright-cli"; };

                    # nix flake check: the pinned playwright-cli builds from its lock and starts,
                    # and Playwright's recording ffmpeg is where it looks for it
                    check = pkgs.runCommand "session-browser-starts" { } (''
                        export HOME=$TMPDIR
                        version=$(${session-browser}/bin/playwright-cli --version)
                        [ "$version" = ${lib.escapeShellArg playwrightCli.version} ] || {
                            echo "playwright-cli --version printed '$version'" >&2; exit 1; }
                        ${session-browser}/libexec/wt-browser/ffmpeg -version > /dev/null
                        ${session-browser}/libexec/wt-browser/ffprobe -version > /dev/null
                        ${session-browser}/libexec/wt-browser/mailpit version --no-release-check > /dev/null
                    ''
                    + lib.optionalString (playwrightFfmpegBuilds ? ${system}) ''
                        ${session-browser}/share/ms-playwright/ffmpeg-${playwrightFfmpegRevision}/ffmpeg-linux -version > /dev/null
                    ''
                    + ''
                        touch $out
                    '');
                };
        in
        {
            checks = forAllSystems (system: pkgs: { session-browser = (browserFor system pkgs).check; });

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
                    # nodejs_26, the LTS line since 2026-10-28; the release's default nodejs stays 24.
                    node = wrapped "node-${pkgs.nodejs_26.version}" ''
                        for tool in node npm npx; do
                            makeWrapper ${pkgs.nodejs_26}/bin/$tool $out/bin/$tool \
                                --set-default SSL_CERT_DIR ${pkgs.cacert}/etc/ssl/certs \
                                --set-default NO_UPDATE_NOTIFIER 1
                        done
                    '';

                    gh = pkgs.gh;
                    pre-commit = pkgs.pre-commit;
                    ccze = pkgs.ccze;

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
                        paths = [ uv copier node gh pre-commit ccze entire ];
                        pathsToLink = [ "/bin" "/share/man" "/share/bash-completion" "/share/zsh" "/share/fish" ];
                    };

                    # Not in nixodoo-tools: only a project with worktree envs drives it
                    session-browser = (browserFor system pkgs).session-browser;

                    # Vale with docutils' rst2html on its PATH, for the readme fragments: the
                    # prose linter of the style skill's ste-lint.py, which builds it the first time
                    vale = (wrapped "vale-${pkgs.vale.version}" ''
                        makeWrapper ${pkgs.vale}/bin/vale $out/bin/vale \
                            --prefix PATH : ${lib.makeBinPath [ pkgs.python3Packages.docutils ]}
                    '').overrideAttrs { meta.mainProgram = "vale"; };

                    # The voice a demo speaks in: sherpa-onnx reading Kokoro v1.0 (Kokoro-82M,
                    # Apache-2.0) as the k2-fsa/sherpa-onnx release tts-models packs it, about
                    # 370 MB. Not in session-browser: wt-browser.sh record builds it the first
                    # time it records a demo, so a machine that never records one never fetches
                    # it.
                    session-browser-voice = pkgs.runCommand "session-browser-voice-${pkgs.sherpa-onnx.version}" {
                        kokoro = pkgs.fetchzip {
                            name = "kokoro-multi-lang-v1_0";
                            url = "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-multi-lang-v1_0.tar.bz2";
                            hash = "sha256-HKrjB25Dqlu7p000Js6S6+y32h/dDEjn7vQqWnCU74E=";
                        };
                    } ''
                        mkdir -p $out/bin $out/share
                        ln -s ${pkgs.sherpa-onnx}/bin/sherpa-onnx-offline-tts $out/bin/sherpa-onnx-offline-tts
                        ln -s $kokoro $out/share/kokoro
                    '';

                    # nix run github:okolovmark/nixodoo-copier-template -- copy --trust gh:okolovmark/nixodoo-copier-template <dir>
                    default = copier;
                });
        };
}
