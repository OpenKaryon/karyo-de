# Two-stage workspace VPN policy

This is the decision model for a future opt-in network mode. The installed
controller still permits a single VPN per workspace. No configuration file
or desktop setting enables chaining at this stage.

## Ownership

The workspace owner controls the network boundary throughout login, recovery
and logout. The outer worker transports an inner service. Only that service
may use its transport path. Applications must use an active member of the
selected exit group of the inner service. An outer tunnel alone never grants application internet access.

The model accepts two distinct installed declaration identifiers, an opaque
routing group identifier (`exit_group`), and an optional `outer_loss` setting. The default is
`block`. Reject an invalid configuration before starting a protected session.
A missing or invalid declaration must never turn a protected session into an
ordinary one.

| Observed outer state | block | direct-inner-only |
| --- | --- | --- |
| Starting, unknown or deliberately stopped | Closed | Closed |
| Ready | Inner through outer | Inner through outer |
| Confirmed loss after connection | Closed | Inner transport may reconnect directly |

In both modes the owner needs a separate, restricted recovery path for the
outer transport. A normal application has no access to that path. The direct
option exposes the physical source to the inner service's remote endpoints.
It must not expose that source to applications or their DNS lookups.

## Conditions for opening application internet access

1. Install a default-deny boundary before starting application processes.
   Keep the boundary effective during daemon crashes and session changes.
2. On any policy edit, owner restart, path loss, fallback or rebind, close
   application egress first. Issue a new unique generation and discard old
   readiness information. Never restore an open gate from a journal entry.
3. For that generation, require exclusive routing through the chosen exit
   group. Its active member can change automatically. Traffic must never
   switch to a different group, even on the same device. A display name,
   connected status, or periodic source-address check cannot establish
   that invariant. If the backend cannot enforce it, keep the gate closed.
4. Require the workspace DNS path and both IP families to be protected.
   Block unsupported families. Existing flows must obey revocation as well.
5. The policy data types receive observations from the owner. Never accept
   a client-supplied binding as evidence. The model alone does not filter
   packets or close races between an observation and a kernel change.

## Transit filter

`TransitGate` generates atomic nft batches for a dedicated inner gateway.
Only the service runs there. Applications enter over a private link. Install
the table before enabling the link and keep it through namespace teardown.
The input chain denies access to gateway services. Forwarding and IPv4 NAT
depend on an expiring tunnel index. Revocation affects established flows.
IPv6 forwarding stays closed. Rotate the path on revocation before accepting
further observations. Serialize updates within a generation. Flushing a set
alone cannot reject delayed updates to the same set.

Run `profiles/tests/native_vpn_chain.py` from the profiles tree in a fresh
Docker container with Python 3.11+, iproute2 and nftables. Use
`--network=none --cap-drop=ALL --cap-add=NET_ADMIN` and set
`KARYO_TEST_NETWORK=disposable`. Enable container-local IPv4 forwarding,
`net.ipv4.conf.all.accept_local=1`, IPv6 and IPv6 forwarding.
The test uses two VRFs and three virtual links. It exercises real packets,
NAT, link selection, revocation and expiry. The test supplies group evidence
itself and cannot establish actual provider membership or DNS protection.

## Service and carrier filters

`ServiceGate` installs the transit filter and the inner daemon's local
output filter in one transaction. Place only trusted inner services here.
These processes can use loopback and an expiring IPv4 TCP/UDP permit bound
to a single source address and output index. A postrouting check applies
after source translation. Keep application resolvers in the application
namespace. Never put a browser, user resolver or local proxy in the daemon
namespace. The direct link is optional. Its absence always denies fallback.

`CarrierGate` lives in a separate outer namespace. Its only downstream
link receives service packets. Pin the physical uplink at creation and
allow downstream packets only onto the captured outer tunnel. The direct
path never passes through this namespace. The outer client's own local
recovery policy remains a separate requirement.

On every transition, first rotate the service gate to empty permits, then
rotate the carrier gate. Reconcile routes while both are closed. Enable the
carrier if needed, allow the service to connect, and obtain fresh exit
evidence before opening application forwarding. Each namespace has a
separate nft transaction. A failure during reconfiguration must leave
applications closed.

Run `native_vpn_chain.py --carrier` and `native_vpn_chain_service.py` in
two further disposable containers under the same conditions. The first
checks forwarding at the outer hop. The second uses local socket traffic
to check the two service uplinks independently of application transit.
These tests do not launch a live chain.

## Joined kernel test

With Docker on x86-64, run the following from the repository root.
Building downloads packages from the distributions. Omit `--build` for
subsequent runs using the same two local QA images.

```sh
python3 profiles/tests/run_vpn_chain_vm.py trixie --build
python3 profiles/tests/run_vpn_chain_vm.py resolute --build
```

QEMU runs without disks or network adapters. Its initramfs contains the
distribution kernel modules, tools, fixture and local profile modules.
The guest creates seven network namespaces, including an independent
neighbor and an observer. The fixture runs two nested WireGuard tunnels
with ephemeral keys. It checks TCP, UDP, a DNS question and answer, both
observed peer endpoints, translated sources, direct service reachability,
loss, rerouting and restoration. Guest teardown removes the namespaces.

The observer is in the guest. The standalone DNS exchange tests packet
delivery to a known resolver. It does not exercise desktop resolver
selection. The fixture supplies the group binding and loss events itself.
It does not test a third-party client, authentication or the installed
session lifecycle.

## Installed acceptance still required

Use disposable services and distinct test sources for physical, outer and
inner paths. Observe traffic at the receiver throughout transitions, including
new and established TCP, UDP, DNS and IPv6. Include cold boot, outer failure,
inner failure, automatic peer replacement, reconnect, deliberate disconnect,
owner restart and teardown. Check both loss modes and an independent active
neighbor. Confirm positive delivery before and after each negative interval
and account for receiver downtime separately from successful blocking.
