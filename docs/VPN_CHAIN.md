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

## Cold startup

`ChainNetworks.start` takes three fresh workspace namespaces and a fourth
upstream namespace from the owner. Its four point-to-point networks are
local to that workspace. A strict-only lifetime can omit the direct link
entirely. In that case enabling direct recovery needs a new lifetime.

Create both ends of each link down, without addresses. Capture peer indices,
install the two empty gateway filters and recheck all pairs before enabling
forwarding or configuring addresses. Leave the service without a default
route until its first authorized transition. Applications have a single
path to the service, with IPv6 disabled. Only a separate renewal may enable
transport recovery. A failed startup retains the dedicated namespaces for
owner cleanup and must never fall back to an ordinary workspace.

The controller calls `ChainNetworks.route` inside the closed transition.
An unexpected main default prevents the change. The upstream owner remains
responsible for providing the physical path, preserving its own namespace
and keeping session processes out of that path.

## Profile uplink lifetime

`ChainUplink` is a dedicated profile network. The host still sees one
point-to-point link and a single source address. The uplink has no desktop
processes. Inside it, only the captured outer and optional direct service
links can forward IPv4 TCP or UDP to the profile link. Return packets must
belong to established or related flows. Local input and output are closed.

Under the profile lock, create the uplink, attach the three named domains,
then pass the application domain to session consumers. Keep the outer
transport and inner service in their respective domains. No application
may run directly on the uplink. The host physical gateway still requires
its regular forwarding lifecycle and route checks.

Retire the controller before releasing services. A busy domain prevents
detaching any of the three. Once all consumers are gone, detach the domains,
wait for the captured virtual links to disappear, stop host forwarding,
then close the uplink. Unknown identities and timeouts retain the lifetime.
The installed login path still needs separate service and session integration.

The diskless test uses a real profile link and a separate ordinary profile.
A local receiver in the guest observes the recovery source and sends a
reply. This particular test stops at that receiver and does not change
host forwarding or use an external network.

## Controller restart

The runtime journal uses schema 24 when a chain is first attached. It writes
a creation intent before allocating the domains and records their kernel
identities and paired links before returning the controller. No endpoint,
client secret, exit selection, permission or readiness flag is serialized.
Unacknowledged creation stays pending for ownership review.

On restart, match the uplink, child namespaces and surviving link ends.
Disconnect the application interface and the two possible transport paths
before checking for busy consumers. Never recreate a live controller from
a receipt. An interrupted removal may have already removed a prefix of
the ordered application, inner and outer domains. Retain the record on
unexpected disappearance, changed identity or remaining consumers. Clear
the chain receipt before the existing host forwarding and network recovery.

The diskless tests kill a separate controller process during recovery traffic
and after unlinking the first domain. A replacement with the same name must
survive untouched. These tests use synthetic account and login records.
The chain receipt currently excludes ordinary DNS, service and login records
to prevent attaching those consumers to the forwarding-only uplink.

## Kernel transactions

The root lifetime owner supplies `kernel_controller` with three independent
`NetworkPin` values from open network descriptors and the device and inode
captured at creation. Keep the descriptors open until the controller retires.
The writer checks a private duplicate of the target descriptor and passes
that same duplicate to the child applying one bounded nft batch. The owner
thread stays in its own network. Name reuse cannot redirect the transaction.

Descriptor checks establish kernel identity only. The session owner remains
responsible for assigning roles, verifying links, retaining the journal on
failed cleanup and rejecting untrusted network references. The diskless
guest exercises name reuse and recycled descriptors before starting traffic.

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
path never passes through this namespace.

The controller also requires a `RecoveryGate` on this physical link. The
owner supplies a fixed, bounded list of IPv4 destinations with exact
transport protocols and ports. No hostname lookup or wildcard enables
egress. Match the fixed source and interface on output and after NAT.
Accept established replies from the permitted endpoints. The namespace
must contain only the authorized transport and its dedicated services.
A socket UID or an owner-set kernel mark is an extra filter inside this
boundary. Neither permits sharing it with unrelated processes.

Install with empty permits. Renew the initial path while the worker starts.
Recovery remains available on confirmed loss, even in strict mode. A
deliberate stop, revocation, expired renewal or retirement closes this
exception too. A change of services or endpoints needs a fresh network
lifetime. The installed owner still needs to source and revalidate the
endpoint catalog independently of application input.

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

## Controller lifetime

`ChainController` belongs to one pair of fresh gateway namespaces. The
owner supplies synchronous, namespace-bound nft writers and a callback
that only reconciles routes. Install the empty filters while links are
down. Each transition checks its previous generation under a lock, closes
both paths, changes routes, and permits service bootstrap. Direct recovery
requires prior authorization and a previously connected carrier. Initial
loss, loss after a deliberate stop and a simultaneous change of policy
all keep the direct path shut.

Use `renew(path, observe)` with a bounded owner callback that samples current
evidence. Never replay a cached positive result. Sampling runs outside the
lock. Withdrawal via `renew(path)` leaves only service recovery enabled.
A newer renewal, transition or retirement invalidates pending callbacks.
An observation that fails or exceeds the lease budget puts the pair into
recovery. The timeout uses the boot clock to include suspended time. Call
`transition` even if the transport stays the same when withdrawing
authorization, changing group or rebinding devices. On a failed transaction
the controller stops renewing, tries to close both gates and refuses reuse.
The supervising owner must retain the captured networks and stop consumers
if closure is uncertain. Use a new lifetime after cleanup.

These callbacks are an internal ownership boundary. They do not authenticate
external clients or determine group membership.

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

## Application DNS

`ChainDNS` renders a private dnsmasq configuration for one application
network. Use an explicit upstream that is reachable through the approved
exit. Keep host nameservers, search paths and hosts files out of the
configuration. Supply the immutable configuration on stdin with
`--conf-file=-` and bind the application resolver file to loopback.
The process must be isolated from the host, outer and service networks.

The owner supplies a fixed peer suffix and a verified set of IPv4 records.
The zone stays local even when empty. Only the owner asks the service
resolver about advertised names and verifies the replies against the
authenticated inventory. Never relay arbitrary application queries to that
resolver. A missing private name must remain local. The forwarding guard
controls external DNS over TCP and UDP like any other application traffic.

The diskless test image includes `dnsmasq-base`. Installed supervision still
needs to own the loopback socket and process, retire the old view on changes
and check a new view before granting application transit. The configuration
does not flush application caches or implement arbitrary private zones.

## Installed acceptance still required

Use disposable services and distinct test sources for physical, outer and
inner paths. Observe traffic at the receiver throughout transitions, including
new and established TCP, UDP, DNS and IPv6. Include cold boot, outer failure,
inner failure, automatic peer replacement, reconnect, deliberate disconnect,
owner restart and teardown. Check both loss modes and an independent active
neighbor. Confirm positive delivery before and after each negative interval
and account for receiver downtime separately from successful blocking.
