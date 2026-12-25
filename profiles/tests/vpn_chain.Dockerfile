# SPDX-License-Identifier: GPL-3.0-or-later
ARG DIST=trixie
ARG PAYLOAD=guest
FROM debian:trixie-slim AS trixie
FROM ubuntu:26.04 AS resolute
FROM ${DIST} AS guest
ARG DIST
ARG SERVICES=no
RUN set -eu; export DEBIAN_FRONTEND=noninteractive; apt-get update -qq; extra=; if [ "$SERVICES" = yes ]; then extra="systemd systemd-resolved dbus xdg-dbus-proxy"; fi; \
    apt-get install -y --no-install-recommends -qq $extra busybox-static kmod cpio python3 nftables wireguard-tools iproute2 dnsmasq-base; \
    mkdir /kernel; cd /kernel; \
    if [ "$DIST" = trixie ]; then meta=linux-image-cloud-amd64; else meta=linux-image-virtual; fi; \
    pkg=$(apt-cache depends "$meta" | awk '/Depends: linux-image-[0-9]/ {print $2; exit}'); \
    ver=${pkg#linux-image-}; echo "$ver"; \
    apt-get download "$pkg"; if [ "$DIST" != trixie ]; then apt-get download "linux-modules-$ver"; fi; \
    for file in *.deb; do dpkg-deb -x "$file" /; done; depmod "$ver"; \
    cp "/boot/vmlinuz-$ver" /kernel/linux; \
    test -s /kernel/linux
RUN if [ "$SERVICES" = yes ]; then DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends -qq libpam-systemd dbus-user-session; fi
ARG LOGIN=no
RUN if [ "$LOGIN" = yes ]; then DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends -qq labwc passwd; fi
FROM guest AS toolchain
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends -qq \
    build-essential cargo cmake ninja-build qt6-base-dev qt6-base-dev-tools qt6-svg-dev qt6-wayland \
    qt6-wayland-dev qt6-wayland-private-dev qt6-base-private-dev libpam0g-dev \
    liblayershellqtinterface-dev libpolkit-qt6-1-dev qt6-l10n-tools libarchive-dev

FROM toolchain AS desktopbuild
COPY . /src
# The configuration requires Cargo and its home. The targets below include no Rust
# program, so the home can stay empty and no crates are installed.
RUN mkdir /cargo-home && cmake -GNinja -S /src -B /build -DCMAKE_INSTALL_PREFIX=/usr \
      -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS_RELEASE="-O0 -DNDEBUG" \
      -DBUILD_TESTING=ON -DKARYO_BUILD_APPS=OFF -DKARYO_BUILD_PROFILE_LOGIN=OFF \
      -DKARYO_CARGO_HOME=/cargo-home \
    && cmake --build /build --parallel 2 --target karyo-desktop-accounts-test \
    && ctest --test-dir /build --no-tests=error --output-on-failure -R '^desktop-account-discovery$' \
    && cmake --build /build --parallel 2 --target karyo-shell karyo-lock karyo-style-plugin \
    && for component in session shell lock style fonts; do \
        DESTDIR=/stage cmake --install /build --component "$component-runtime" || exit 1; done

FROM guest AS desktop
RUN set -eu; apt-get update -qq; \
    libs=$(apt-cache pkgnames | grep -E '^lib(layershellqtinterface|polkit-qt6-1-)[0-9]+$'); \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends -qq \
        $libs qt6-wayland libqt6svg6 libqt6widgets6 libqt6network6 wtype xkb-data fontconfig
COPY --from=desktopbuild /stage/ /
RUN karyo-session --check && ! (ldd /usr/bin/karyo-shell; ldd /usr/bin/karyo-lock) | grep 'not found'

FROM ${PAYLOAD} AS image
ARG SERVICES
ARG LOGIN
RUN if [ "$SERVICES" = yes ]; then extra=; if [ "$LOGIN" = yes ]; then extra="polkitd pkexec"; fi; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends -qq python3-dbus python3-gi gir1.2-glib-2.0 $extra; fi
RUN set -eu; cd /; \
    mkdir -p run tmp proc sys dev lab; \
    { find usr usr/share run tmp proc sys dev lab -maxdepth 0 -print0; find bin sbin lib lib64 etc usr/bin usr/sbin usr/lib usr/lib64 usr/libexec \
      usr/share/dbus-1 usr/share/polkit-1 usr/share/karyo usr/share/fonts usr/share/fontconfig usr/share/X11 usr/share/xkeyboard-config-* usr/share/labwc usr/share/icons -xdev \
      ! -path 'usr/lib/firmware*' ! -path 'usr/lib/debug*' ! -path 'usr/lib/modules/*/kernel/drivers/gpu/*' ! -path 'usr/lib/modules/*/kernel/drivers/media/*' ! -path 'usr/lib/modules/*/kernel/drivers/sound/*' \
      ! -path 'etc/hosts' ! -path 'etc/hostname' ! -path 'etc/resolv.conf' -print0 2>/dev/null; } \
      | cpio --quiet --null -o -H newc > /kernel/base.cpio; du -h /kernel/base.cpio
FROM trixie
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install --no-install-recommends -qq -y qemu-system-x86 cpio
COPY --from=image /kernel/linux /kernel/base.cpio /guest/
