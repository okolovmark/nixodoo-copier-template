{
    description = "copier for nixodoo-copier-template, with the uv and git its tasks run";

    # Only for generating a project: from then on the project's own dev-server
    # profile carries copier and uv (template/flake.nix.jinja).
    inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

    outputs = { self, nixpkgs }:
        let
            systems = [ "x86_64-linux" "aarch64-linux" ];
            forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
        in
        {
            # nix run github:okolovmark/nixodoo-copier-template -- copy --trust gh:okolovmark/nixodoo-copier-template <dir>
            packages = forAllSystems (pkgs: rec {
                copier = pkgs.writeShellScriptBin "copier" ''
                    export PATH=${pkgs.lib.makeBinPath [ pkgs.uv pkgs.git ]}:$PATH
                    exec ${pkgs.copier}/bin/copier "$@"
                '';
                default = copier;
            });
        };
}
