{
  description = "gpucc-ROCm-HIP — Experimental GPU-based C compiler ported to AMD ROCm / HIP";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/0a961f2ba865a8881a7689536f72d7a37a9b0c9b";

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = import nixpkgs { inherit system; };
    in
    {
      devShells.${system}.default = pkgs.mkShell {
        hardeningDisable = [ "all" ];

        buildInputs = with pkgs; [
          elfutils
          openssl
          zlib
        ];

        packages = with pkgs; [
          rocmPackages.clr
          rocmPackages.hipcub
          rocmPackages.rocprim
          rocmPackages.rocminfo
          gnumake
          gcc
          binutils
          python3
          qemu
          lz4
          cpio
          gzip
          zstd
          which
          flex
          bison
          bc
          perl
          openssl
          elfutils
          e2fsprogs
          busybox
          curl
          xz
          diffutils
          pkg-config
          kmod
          gnutar
          gawk
          findutils
          file
        ];

        HIPCUB_INCLUDE = "${pkgs.rocmPackages.hipcub}/include";
        ROCPRIM_INCLUDE = "${pkgs.rocmPackages.rocprim}/include";
        ROCM_CLR_PATH = "${pkgs.rocmPackages.clr}";
        ROCM_DEVICE_LIB_PATH = "${pkgs.rocmPackages.rocm-device-libs}/amdgcn/bitcode";

        NIX_CC_WRAPPER_TARGET_HOST_x86_64_unknown_linux_gnu = "1";
        NIX_BINTOOLS_WRAPPER_TARGET_HOST_x86_64_unknown_linux_gnu = "1";
        PKG_CONFIG_PATH = pkgs.lib.makeSearchPath "lib/pkgconfig" [
          pkgs.elfutils.dev
          pkgs.openssl.dev
          pkgs.zlib.dev
        ];
        NIX_CFLAGS_COMPILE = builtins.concatStringsSep " " [
          "-isystem ${pkgs.elfutils.dev}/include"
          "-isystem ${pkgs.openssl.dev}/include"
          "-isystem ${pkgs.zlib.dev}/include"
        ];
        NIX_LDFLAGS = builtins.concatStringsSep " " [
          "-L${pkgs.lib.getLib pkgs.elfutils}/lib"
          "-L${pkgs.lib.getLib pkgs.openssl}/lib"
          "-L${pkgs.lib.getLib pkgs.zlib}/lib"
        ];
      };
    };
}
