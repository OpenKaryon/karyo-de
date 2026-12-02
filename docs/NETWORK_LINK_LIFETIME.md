# Stable addresses during native link creation

A fresh Ubuntu service fixture exposed a race before its DNS worker or VPN
started: the owner recorded the kernel-random host-veth MAC, then the native
`99-default.link` persistent-address policy replaced it. The recorded namespace,
indices and ownership aliases still matched, but the strict MAC receipt check
correctly retained the changed pair instead of adopting it.

New pairs explicitly assign both MAC addresses in the initial `RTM_NEWLINK`
operation. The locally administered unicast values depend on the opaque
namespace lifetime and endpoint role. They are resource labels, not caller
credentials. This marks the addresses as userspace-assigned before udev can
handle the link. The standard
[systemd link implementation](https://github.com/systemd/systemd/blob/main/src/udev/net/link-config.c)
leaves `NET_ADDR_SET` addresses unchanged under its generated-address policy.
No global link policy, physical NIC setting or ownership check is disabled.

Existing receipts keep their original interpretation. Restore still compares
the actual captured MACs, indices, aliases and namespace; it does not calculate
new addresses for an existing pair or repair a changed object implicitly.

The focused network/journal models pass 42 cases. Real Debian 13 and Ubuntu
26.04 fixtures settle the native udev queue, check the explicitly assigned
addresses and assignment type, then create independent resolver/service
contexts. Repeated service startup, owned shutdown and host-baseline restoration
pass on both bases. No retry adopts a changed interface.
