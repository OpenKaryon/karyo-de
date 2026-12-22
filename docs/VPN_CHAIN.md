# Two-stage workspace VPN policy

The opt-in network mode is under development. The host can load a
registered launch inventory for a protected child. New account provisioning
accepts a separate private launch seed. Application egress still requires
an authority that can enforce the selected exit group.
Ordinary workspaces retain their single VPN mode.

## Persisted workspace settings

The trusted child provisioning API accepts a validated `ChainPolicy` as
`vpn_chain`. It saves the complete settings before account activation under
the same configuration lock. The workspace settings file uses `VPN=chain`
with `VPN_OUTER`, `VPN_INNER`, `VPN_EXIT_GROUP` and `VPN_OUTER_LOSS`.
The last field defaults to `block` when omitted. Serialization writes it
explicitly. A partial definition, repeated key or combination with
`VPN=none` fails validation. Ordinary settings retain their original bytes.

The plain network allocator checks the target before journal creation.
The guarded allocator requires a stored policy and checks the exact
policy again before creating downstream interfaces. Changing settings
does not retrofit a running session. An existing session cannot be
selected as a protected target by its login name alone. Do not provision
a production workspace until the assignment owner can guarantee exclusive
egress throughout a route change.

For a new child, the root composition process supplies a validated
`ChainPolicy`, a `ChainSeed` parsed from its private installation input
and the workstation role to `AccountProvisioner.add` as `vpn_chain`,
`chain_seed` and `workstation`. The seed includes both declaration digests,
four reserved links, DNS inventory and recovery endpoints. It never
supplies a UID, an executable, a live interface or an authorization.
The desktop verifies the packages before allocation and binds the real
local account under the configuration lock. The initial loss policy also
sets the next-login choice. Both settings and inventory must be readable
and consistent before activation.

A failed activation can roll back only while the account is known to be
locked and the published inventory still matches. An existing inventory,
uncertain publication or changed file requires administrator review.
Subsequent initialization uses `verify_installed` under the lock without
restoring the initial loss choice.

## Loss policy in Settings

In the protected workspace, open **Settings → Accounts → Workspaces → Outer
VPN failure**. The description shows the current mode. The selection applies
after signing out of that workspace and back in. Switching away and keeping
the session alive preserves the current mode. The same choice is available
through either of these commands.

```sh
karyo-desktops chain-loss block
karyo-desktops chain-loss direct-inner-only
```

The first choice is the default. The second permits the inner service to
reconnect directly on confirmed transport loss and can reveal the physical
address to VPN peers. It never gives applications a direct route. A pending
choice cannot certify an exit, authorize a loss event or relax the current
firewall. Without trustworthy event and exit evidence the gates stay closed.

Each command maps to a separate, parameterless helper with fresh local
authentication. The helper confirms the active caller before and under the
configuration lock. It writes only that account's next choice. A cancelled
prompt leaves the file unchanged. The owner consumes the choice only on
cold startup after excluding active and retained logins. This happens
before network allocation. A failed launch cannot retry with the old mode.

### Provisioning both choices

For a selectable child, initialize `DesktopSettings.next_outer_loss`
to the recipe's effective policy (default `block`). The serialized key is
`VPN_NEXT_OUTER_LOSS`. Reserve a separate non-overlapping point-to-point
subnet with `chain_inventory.install(store, plan, direct_link=subnet)`.
Schema 2 binds both allowed modes to one immutable service inventory and
checks the reserved subnet against the other links, recovery destinations
and physical uplink. Only the direct mode creates this link. The user
cannot provide a subnet, change packages or select a different exit group
with this setting.

Without the new field the original fixed schema 1 still applies. Such
workspaces and ordinary VPNs have no selector. Adding a preference to an
old file alone fails inventory validation. Upgrade the account helpers,
shell, lock and Settings together before enabling the field. An earlier
lock rejects unknown settings and stops startup. Rebuild graphical QA
guests when changing the shared account parser. Provide both registered
packages before processing the external launch inputs.

## First entry

The host switcher requires a matching launch inventory for the current
child account and policy. A trusted provisioner calls
`chain_inventory.install` under the profile lock after registering both
packages. The generated `/etc/karyo/chain-launch.d/<account>.json` is
root-owned, mode `0600`, and contains no credentials. It binds the child
account, family owner, workstation role, policy, declaration hashes,
gateway subnets, DNS records and recovery destinations. The application
and service networks never accept these values from a switch request.

The host reads the canonical file on each cold switch. It checks both
installed declarations before allocating the network, discovers the
physical route again and binds the plan to this login. Missing, malformed
or outdated inventories stop entry before gateway allocation. Changes during use invalidate the transport authorization at
the next owner check. Provision replacements with the workspace stopped.
A running session cannot adopt another configuration. The isolated test
supervisor can also supply a transient plan directly in process.
A restart cannot recover a plan from journal data. A strict plan has no
direct service link. An explicitly configured fallback requires one.
The switcher builds the closed gateway and private DNS, publishes the
resolver and starts the PAM child behind its filtered bus. Registration
precedes seat activation. The caller, plan and DNS publication must
remain current through the final activation check. Any failure leaves
ordinary startup disabled for this target.

## Returning to a running child

The host switcher requires a single acknowledged child session in its
live registry. Check its login, console, compositor, namespace consumers,
gateway links, private resolver and filtered bus before asking for locks.
The configured policy must still match the controller. After locking and
caller confirmation, check the captured transport and DNS publications,
journal, process handles and compositor view again before moving the seat.
Withdrawal or republication during the switch invalidates the first check.

A closed internet gate permits local work with a live resolver. Selecting
a workspace never renews transport or application permits. An old journal
after an owner restart can only authorize cleanup. If a departing child
has a protected primary account without a verified return path, use the
existing native greeter selection rules.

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
| Declared TUN attached | Inner transport only | Inner transport only |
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

## Changing the exit group membership

Only the trusted owner of an exclusively managed service may publish its
assignment. The controller does not discover server policy. An adapter
must prevent selection of an unrelated exit for the entire permit lifetime,
including changes between observations. This includes more specific routes
to other peers. If a service can automatically accept an unrelated route
on the same tunnel without advance notice, leave application access closed.
Polling the current selection can detect this after traffic has already
passed.

### Editing server policy

Before submitting an edit, the exclusive writer must stop new assignments
across affected logins. For each active controller call
`edit = prepare_exit_edit(path)`. A returned handle confirms that the
local application permit has been flushed and new discovery is suspended.
Abort the edit if any withdrawal failed. Keep the handle in its owner.
Do not pass it to the service, serialize it or reuse it with a new owner.

The service may reconnect while the edit is pending. Replacing the
transport or DNS does not release the hold. Confirm the final assignment
at the authority and wait until the client has applied it. Only then call
`finish_exit_edit(edit)`. This allows new discovery and leaves applications
closed. On a timeout or unknown result keep the hold until reconciliation.
Do not release it unconditionally in a cleanup handler.

For installed workspace networks, preparation also writes a private entry
under `chain-edits.d/<uid>/pending.json` in the profile configuration directory.
The owner synchronizes both file and directory before returning the handle.
Each UID has its own directory lock.
The file records the profile UID, service IDs, exit group, operation and
current holder. It contains no membership, credentials or authorization.
The loss preference may change between logins. A change to the group or
services requires separate reconciliation. A damaged or unexpected entry
blocks discovery. Preserve this directory across upgrades and recovery.

An unfinished operation survives controller death, logout and cleanup of
the runtime journal. A new login can use local applications and reconnect
the service. It cannot begin discovery while this UID has a pending entry.
After the previous owner is gone, the trusted writer can reclaim it with
`edit = recover_exit_edit(path)`. This rotates the holder and preserves
`edit.operation` for correlation with the writer's own records. Check the
server outcome and applied client assignment before finishing. Neither
reclaiming nor finishing grants access. An uncertain failure to prepare
never authorizes a remote write. If the operation cannot be recovered,
keep applications offline pending administrator review.

The marker covers a single local workspace UID. It cannot stop a server
administrator from changing policy or cover other devices and new UIDs.
The exclusive writer still needs to coordinate all affected clients,
including ones without an active network at the time of the edit. Keep
egress closed if the writer cannot guarantee that coordination. The
diskless two-process recovery test simulates the writer's reconciliation
after killing the first owner. It does not contact a policy server.

### Discovering an assignment

1. Call `begin_exit_change(path)` before asynchronous discovery of a stable
   assignment. This withdraws the application permit while preserving
   service transport and the local DNS observer. Another discovery can
   supersede this ticket. It cannot reserve an interval for a policy edit.
   Discard the returned ticket for a withdrawal without a replacement.
2. While the gate is closed, validate the exclusive routing policy, exact
   group, complete set of allowed peer identities and captured inner tunnel
   index. Pass these to `publish_exits(path, ticket, group=..., members=...,
   tunnel_index=...)`. Use a nonempty frozenset of peer IDs. Publication
   consumes the ticket and leaves the gate closed.
3. On each renewal, observe the actual service and supply an `ExitBinding`
   referencing that exact assignment object. A peer switch within the same
   published set is permitted. A different interface or an unlisted peer
   invalidates the assignment. For a managed carrier use
   `renew_exit(path, assignment, observe)`. It requires the current private
   resolver and returns true only after applying a valid forwarding permit.
   The combined `renew(path, observe)` operation for a single owner can
   also return true after applying a closed policy.
4. Repeat discovery after any withdrawal, transport transition, change
   to the DNS observer or failed readiness check. Pending discoveries and
   old observations cannot restore a revoked assignment, even when the
   group, interface and peers are unchanged. Keep both tickets and
   assignments in the owner process only.

### Continuous observation of a managed exit

After the trusted owner starts discovery it may pass the ticket to
`ExitWatch.start(controller, path, ticket, group=..., members=...,
tunnel_index=..., observe=...)` from `chain_exit_watch`. This replaces
steps 2 and 3. The owner must already control the full assignment and
prevent changes outside it. No client call, saved setting or previous
observer can supply this authority.

The callback receives the exact assignment and returns a fresh
`ExitBinding` or `None`. Use bounded reads of the service and its kernel
state. It runs synchronously once and then in a dedicated thread, outside
the controller lock. Keep observations independent of the host event loop
and bind every read to the same captured service. An observed member can
change within the assigned set. A changed path, withdrawn assignment or
missing DNS view ends observation. A missed deadline, including time asleep,
requires fresh discovery. An exception while reading the provider withdraws
application access and is reported to the owner.

Call `watch.close()` before releasing any resources used by the observer.
It withdraws the matching assignment before waiting for a slow read.
Closing an old watch cannot cancel a newer assignment. Treat failed
shutdown as pending cleanup. A watch never rediscovers or selects an exit.
An installation without a trusted assignment owner cannot start a watch.

The managed carrier uses `refresh_links(path)` for the two service links.
It never refreshes an application permit, cancels discovery or invalidates
an outstanding observation. Conversely, an exit observation only updates
the application forwarding set. It cannot extend direct recovery. An
expired set stops matching even if the other owner is healthy. Every
transport transition still replaces both sets before changing routes.
An installed workspace without an exclusive assignment authority retains
the closed policy.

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

An optional physical identity in the supervisor inventory activates the
ordinary journaled forwarding lease before the downstream domains exist.
Discovery must match a second time before any allocation. The physical
subnet must be disjoint from the workspace pool and the internal links.
A protected host forwarding table also drops locally addressed input
from the workspace port. After source translation, packets from that
port must match the captured physical interface index, IPv4 next hop
and translated source. This includes established traffic and prevents
a newly preferred route via another gateway on the same adapter from
silently carrying a recovery socket. Directly connected destinations
without that next hop are unavailable. A changed uplink requires a
fresh protected binding. Never apply the ordinary route refresh template
to the protected table.

The administrator must already have enabled forwarding and configured
network service cooperation. The application DNS view never receives the
physical resolver seed. Without a physical identity the login only sets
up the internal topology and does not request host forwarding.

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
The chain receipt excludes the ordinary uplink resolver, network clients,
worker collection and main login. An application-side child preparation
uses a separate DNS projection and a filtered bus.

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

A routing service can insert an earlier accept verdict into a forward
base chain. Both gateways also check the live transit set in postrouting
before source NAT. This covers the application link in both directions
without applying transit policy to the service's own recovery traffic.
Path replacement rotates the regular transit chain and preserves rules
inserted into the forwarding base chain.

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
configuration. The supervised unit receives the immutable view as a
systemd credential. The temporary root-only input is removed after launch.
The forwarder runs under the resolver service account in the application
network with only the privileged port binding capability.

The owner supplies a fixed peer suffix and a verified set of IPv4 records.
The zone stays local even when empty. Only the owner asks the service
resolver about advertised names and verifies the replies against the
authenticated inventory. Never relay arbitrary application queries to that
resolver. A missing private name must remain local. The forwarding guard
controls external DNS over TCP and UDP like any other application traffic.

Install `dnsmasq-base` when using this role. Journal schema 26 adds a
separate forwarder receipt. Readiness requires the captured process to own
both loopback listeners on port 53. The journal stores the execution and
namespace identities without the zone contents. After restart the observer
can retire the old instance. A new inventory requires a new unit.
A journaled network starts with application forwarding closed. Call
`JournalForwarder.publish(path)` after validating the current zone. Publication
withdraws the previous permit and cancels outstanding observations. Opening
the path requires a subsequent renewal with exit evidence, live bus and
resolver processes, and both listeners still held by the pinned forwarder.
A transport transition requires another publication. Planned removal closes
the permit before stopping the service. An unexpected loss is detected on
renewal or covered by expiry of the current permit if the owner stalls.

The liveness check does not establish upstream reachability or flush
application caches. A change to the trusted inventory still requires the
owner to withdraw the old view and supply a replacement.

## Session placement

For an attached gateway, borrow `ApplicationNetwork` from its owner.
Use the `chain-applications` resolver view with an empty seed and the
filtered host bus. The user manager, graphical session and private
resolver all target the captured application namespace. Admission checks
the paired gateway devices and requires a live controller even while the
path is blocked. Retirement allows existing services to drain.

The private resolver uses the loopback forwarder with no fallback servers
or response cache. Do not copy upstream DNS into this view. The service bus
does not grant control of the network manager. The ordinary physical
resolver plan cannot attach to the gateway or its application network.

The diskless test compares the generated unit properties and runs an
unprivileged process in the resulting namespace. It checks that the
recovery receiver stays unreachable after a successful recovery exchange.
The service manager fixture below starts those units. Recovery with a
running graphical desktop remains a separate acceptance step.

### Host services for registered children

Registered children use the same per-UID host network policy as ordinary
sessions. The host installs the policy before starting application processes.
The actual system bus can then identify the caller of a privileged helper.
The policy denies the profile UID access to the host NetworkManager,
resolved and networkd destinations. Each transport retains its private
resolver bus. The application namespace and DNS mounts stay isolated.
See [Host network policy](HOST_NETWORK_POLICY.md) for the trust assumptions.

Schema 32 records this combination. Admission verifies the captured policy
and the host bus socket. Teardown removes the policy after the login and
user manager stop. Recovery quarantines the gateway first and retains a
rule if it cannot verify ownership or offline state. A protected child
cannot contain both a proxy receipt and a host network rule.

The earlier explicit proxy mode remains available for isolated fixtures
and their existing receipts. A proxy presents its own UID to host services,
so that mode cannot represent a privileged helper to polkit.

### Service manager fixture

```sh
python3 profiles/tests/run_vpn_chain_vm.py trixie --services --build
python3 profiles/tests/run_vpn_chain_vm.py resolute --services --build
```

This separate diskless guest boots systemd as PID 1. It starts the private
bus, resolver and filtered host proxy using their regular unit definitions.
The guest starts the real per-user manager with the prepared drop-in.
An ordinary transient client started by that manager inherits its network
and mounts without any extra application properties. It verifies both the
network and bus socket identities, checks the mounted stub file and uses
libc for a peer lookup. Only the guest test harness controls the lifetime
of this disposable user manager. The fixture stops its local forwarder
and expects an unsuccessful lookup before restarting with a different
answer. All uplinks stay blocked throughout. The fixture supplies the
zone without a graphical login or remote peer directory.

Journal schema 25 binds the resolver and host proxy to the application
namespace of an acknowledged gateway. Physical seed updates and proxy
receipts from other networks are invalid. After controller loss, recovery
quarantines the application link and the transport links before inspecting
services. It can reattach observers without constructing a new controller.
A live application keeps the services and journal in place. Once it exits,
recovery stops the captured proxy and private DNS before removing links.
The guest checks this sequence by killing its own controller, keeping a
consumer alive for the first recovery pass and retrying after it exits.

### Child session lifetime

Schema 27 allows an originating login to prepare a child against the
captured application network. Supply the acknowledged forwarder to
`JournalSession.start` with the filtered bus enabled. The preparation
phase installs the user manager policy before starting the proxy. The
graphical launcher checks the current application network and proxy
again before entering PAM. Ordinary physical DNS refresh skips this
projection. The gateway owner must handle physical path changes separately.

After controller loss the registry pins the recorded domains and disables
their application and upstream links before examining the manager. A live
manager or graphical process keeps its journal and policy. Once they have
exited, recovery verifies the original policy and stops the proxy before
removing the manager drop-in. Only then can it retire private DNS and
the network. An incomplete manager preparation without a receipt needs
review. Recovery cannot reissue an internet permit.

The service guest supplies a synthetic source login and starts the actual
user manager and an ordinary client after preparation. It tests normal
shutdown and kills the controller with the manager still running. This
covers the interval before graphical login. The fixture does not start
the compositor or perform a seat switch.

### Inactive graphical login

Build the optional login guest and run both cases on each base.

```sh
for base in trixie resolute
do
    python3 profiles/tests/run_vpn_chain_vm.py "$base" --login --build
    python3 profiles/tests/run_vpn_chain_vm.py "$base" --login --crash
done
```

This guest uses the packaged compositor executable for identity checks
and installs the production session templates and PAM stack in memory.
Its synthetic source record stands in for the originating login. The
child has a fresh local account and no external network. The test starts
the real PAM child on a free inactive console, checks the waiting process,
and launches a DNS client through its user manager. Both must inherit
the application network and filtered host bus.

The normal run closes the inactive login and waits for logind to release
its manager. The crash run interrupts only the owner. The replacement
registry must quarantine the child without adopting it, then wait for
the original entry timeout and natural manager exit before retirement.
Neither case activates the console or runs the desktop shell.

## Active graphical login

```sh
for base in trixie resolute
do
    python3 profiles/tests/run_vpn_chain_vm.py "$base" --desktop --build
done
```

The desktop image compiles the shell, lock and style from the local DE
commit. The test runner supplies the current profile modules and login
templates when booting the guest. Rebuild after changing graphical
components. The guest has no external network adapter, persistent disk
or display on the host.

Two ordinary test users run separate headless compositors. The first
login starts on the foreground console with a private network and a UDP
responder. The second uses the journaled child startup and seat switch.
Start launches a temporary desktop entry by search. Its process reports
the UID, namespace, system bus socket, private DNS answer and display.
Two independent counters check that its datagram to the adjacent carrier
segment reaches the forwarding filter and stops there. The first session
must still answer fresh challenges while the second is active, after its
shutdown and on return to the original seat. The second user exits the
compositor. The normal session registry must return to the original
login and release the child manager policy and all journal entries.

This scenario exercises a closed application gate without an exit. The
first seat uses a test service for its PAM entry. The guest stores a
policy and checks that the host switcher refuses missing and mismatched
inventories before allocation. The guest then supplies the matching
supervisor inventory and uses the same switcher for first entry and
return. Installed inventory discovery, provider authorization and
successful internet delivery through an exit remain separate checks.

## Separate transport resolvers

Each transport can borrow only its captured network. Use a distinct
resolver configuration, service pair and system bus for each of the
outer, inner and application domains. The transport buses accept only
root and the resolver identity. Keep their resolver sockets beneath a
root-only directory and bind each runtime into its own service view.
Ordinary applications keep the application resolver and filtered bus.

Start transport resolvers without host DNS, multicast resolution, cache
or fallback servers. An authorized transport can set and revert link
settings through its private bus. The services guest changes each link
in turn, reads back all three inventories and checks that a regular
application cannot use either transport bus or resolver directory.

Journal schema 28 records the configuration directory, files, service
identities and runtime directories for each transport. New protected
logins require both inventories before manager preparation. Resolver
namespaces must match their respective gateway domains. A switch
checks the captured services again. No saved record grants connectivity.

After owner loss, quarantine the workspace before checking the login.
While the original application is alive, retain the transport services.
After its exit, close the inner pair followed by the outer pair and
finally the application resolver. Recover incomplete creation only when
ownership has been acknowledged. The services guest checks the recorded
processes on both sides of application exit.

## Owner-controlled inner service

A trusted launcher may supply an installed declaration digest in
`ChainLaunch.inner_digest`. The workspace policy selects the inner ID.
The supervisor checks the digest against the exact declaration bytes in
`/usr/share/karyo/inner-services/<id>.json`. A workspace cannot supply
an executable, environment or command line. Existing single-service
declarations use a separate directory and continue to use schema 1.

Schema 2 requires the usual ID, executable, arguments, socket basename
and workstation policy. At most 16 fixed arguments are accepted and the
socket placeholder is required. The optional state directory maps one
native directory under `/var/lib` to persistent workspace state. Two
additional fields are required.

* `environment` maps service options to booleans or the exact
  `{state}` and `{runtime}` placeholders. Use an empty object for none.
* `empty_config` names a single directory under `/etc` to mask with
  an empty read-only mount. Use an empty string for none. This prevents
  legacy configuration import by a daemon on its first start.

Startup follows creation of both private resolver pairs and precedes
application DNS publication and PAM. The gateway must still be in its
original blocked generation. The daemon runs in the inner network. Its
control socket lives under a root-only directory from the first bind.
Applications receive no operator access. The runtime journal requires at least
schema 29 when this service is present. It records the declaration digest,
state directory identity, unit, private network and socket identities.

The forwarder checks the original process handles for both resolver
pairs and the daemon on each readiness probe. A missing dependency
invalidates the session binding. On logout the owner revokes the gateway
before service teardown. Recovery can retire the captured instance but
cannot grant access or resume it from disk.

The launch owner duplicates the captured inner process descriptor. A
dedicated observer waits for process exit independently of DNS checks and
renewals. Exit retires both gates under the controller lock, discards pending
observations and closes recovery even if the kernel tunnel survives. The
same rule applies while the inner service has a direct recovery path.
Releasing the observer also retires the gates before the owner can release
namespace descriptors. An incomplete transaction stays retained. A fresh
workspace network is required to restart after daemon death.

This internal launch path exercises offline startup and ownership.
It supplies neither an interactive enrollment broker nor authoritative
exit membership. An acknowledged daemon or a pending connection never
grants application traffic on its own.

When a gateway closes before the last transport process exits, its
filter can also drop the final TCP segment. The two dedicated service
namespaces set `tcp_orphan_retries` to 1 at creation to bound retransmission
for sockets whose owners have already gone. Application and upstream
namespaces retain their ordinary settings. Cleanup still verifies that
the captured links disappear and retains any uncertain resources.

## Separate activation bus

Before starting graphical consumers with an inner daemon, create an
additional system bus in the outer network. Its socket parent is accessible
only to root. The owner can mount that socket in the outer client unit
alongside its captured resolver directory. Ordinary applications retain
their filtered host service view, original network and private resolver.
Keep both transport resolver buses inaccessible to the workspace UID.

Only root can own the desktop worker name. The workspace account can use
the bus daemon and the three worker calls at their fixed object path.
The private bus has no service activation directories. Verify the original
process descriptor, socket and native invocation. Journal schema 30
records this unit separately and permits recovery for teardown only.

The diskless services test exercises a direct unprivileged sender and
sealed descriptor reply with a fixture on that bus. The owner starts a
separate unprivileged client unit and checks its main process, invocation,
cgroup, executable and mounts around each sender observation. A subprocess
in the same unit cannot activate on behalf of the main process. The fixture
uses a fixed guest program and arguments chosen by the test owner. Never
take a program or argument vector from an activation request.

### Managed graphical client

For a prepared child login the supervisor can supply an outer declaration
digest. The installed file at `/usr/share/karyo/outer-clients/<id>.json`
is owned by root with mode 0644. It has exactly four fields. Set `version`
to 1, `id` to the selected outer service, `worker_sha256` to the digest
of its installed desktop worker declaration and `argv` to the fixed
absolute program and literal arguments. The worker claims one interface.
This requires a trusted launch plan. A workspace preference alone cannot
supply an executable or enable network access.

The installed command `karyo-desktops chain-start` accepts no arguments.
It invokes the fixed polkit helper and submits only the operation name and
protocol version to the host. A caller cannot select a different workspace,
service, executable, direct path or exit. The host checks the active unlocked
child login, account, application namespace, resolver directory and current
registration before and after launch. If the caller loses its seat during
startup the owner retires the new client. A second request while the client
is running is rejected. Success reports only that the client started.
Authorization for its worker remains a separate interactive operation.

The owner checks the active graphical login and captures its compositor
socket before starting the client. A system-managed unit in the workspace
account's user slice allows logind to associate the ordinary process with
the graphical login. Authorize its verified PID, start time and UID through
host polkit. Private bus names are local to that bus. Recheck the sender,
package and workspace before releasing the sealed result.

Journal schema 31 keeps the outer client and worker separate from ordinary
desktop workers. After owner loss close both routes before retiring the
recorded client and worker. Retain incomplete launches or residual network
resources requiring recovery. Never grant a new permit from this record.

A worker handoff binds process descriptors for both the calling client
and the worker. Exit of either or an explicit release rotates the two
permission sets to a fresh blocked generation, revokes recovery and drops
in-flight observations. The private application resolver can still serve
the disconnected local session. Losing a process is ambiguous and cannot
authorize direct reconnection. A live carrier reporting a confirmed
transport outage is a different event. A new connection must separately
configure its route and prove its exit.

Use `--worker` in the diskless test runner for a graphical session with
a test client, native self authentication, a real tunnel and a second
active workspace. The fixture uses a terminal authentication agent.
It does not test a graphical password prompt or an external provider.

## Managed transport bootstrap

When the owner starts the declared graphical carrier with a user-bound
recovery endpoint and a registered inner daemon, it checks the saved plan,
current session and installed identities. It renews only the narrow recovery
path while waiting for the authenticated worker. The original resolver
is published again on each route transition.

The owner checks the committed worker, its captured service view and
the single declared temporary TUN twice before moving the service route.
Both the administrative and lower-layer link states must be up.
This captures an interface, but the managed inner route stays closed
until the client reports readiness. Loss of the tunnel, caller, worker
or policy closes the path. Only the registered recovery endpoints remain
reachable during bootstrap.

### Carrier reports

Only a managed outer activation includes the top-level boolean
`carrier_reporting: true` in its sealed final record. The prepared record
and ordinary single-service activations are unchanged. Use the same
connection and pinned owner as Activate. The method is available on the
private activation bus only.

    org.karyo.DesktopWorkers1.ReportCarrier(ststts) -> ()

The arguments in order are the worker ID, unsigned worker generation,
activation request ID, increasing unsigned serial starting at one,
unsigned send time in CLOCK_BOOTTIME microseconds and phase. A request
belongs to the captured direct sender and the current committed worker.
Reacquiring the same worker invalidates the old request and withdraws
both paths before the new reply. Never reuse an earlier online state.

* `online` requires authenticated transport, a running packet engine
  and an armed guard with no direct routing exceptions.
* `interrupted` means an unexpected outage after online, with the same
  TUN and guard held. Only the optional recovery policy permits the
  inner service to reconnect directly. A subsequent online report
  rotates the path again.
* `stopped` withdraws both paths before acknowledgment. Send before
  disarming, reconfiguration, manual disconnect or exit. Stop takes
  precedence over an undispatched interruption. Errors do not confirm
  withdrawal.

Send immediately on a phase change and every one or two seconds while
online or interrupted. Keep one call outstanding. Reports extending a
path must arrive less than four seconds after sending and expire eight
seconds after sending, including suspend time. Expiry closes the path
even if the desktop owner is polling normally. Repeated observations of
the same phase cannot rotate routes or enable applications. Application
internet remains blocked unless an independent owner can enforce exclusive
membership and keep supplying current observations for this path.

The refresh thread uses the current generation only. Its owner deadline
includes suspended time. A late poll after 30 seconds cannot extend an
expired owner deadline. The kernel retains the shorter per-permit timeout
if the owner process disappears. Explicit shutdown joins the refresh
thread before retiring its descriptors. Distribution provisioning requires
the separate private launch inventory and trusted package declarations.

## Network inspection

The current login and its resolver report the application namespace.
Only the physical peer entry describes the upstream namespace. Inspection
pins both descriptors, checks the caller against the application network
and refuses pending transport changes. It grants no service authority.

The graphical guest models the caller with the captured compositor.
It checks both kernel identities with longer inspection deadlines under
CPU emulation. This does not measure native response time or test the
interactive authorization prompt.

## Emulated physical link

Add `--uplink` to the desktop test to exercise the host forwarding path.
QEMU connects two PCI network adapters to an internal hub. Neither port
has an external backend. Only in this disposable guest the fixture
enables IPv4 forwarding and places the second adapter in a separate
receiver namespace. The normal host discovery code selects the first
adapter and the switcher installs its per-profile routes and firewall.

The receiver checks that an outer recovery datagram cannot arrive before
an explicit renewal. After renewal it must see the address of the first
adapter and send a reply back to the carrier. An application must still
be unable to reach the same endpoint. The guest inserts a more specific
route via a second address on the same receiver. Two counters before
and after the host filter must observe one and zero packets respectively.
The same recovery socket must work after route restoration.

The fixture checks the original
routing rules, main routes, firewall table inventory and forwarding
setting again after both sessions exit. This uses synthetic recovery
traffic. It does not exercise a live VPN client or an internet endpoint.

## Installed acceptance still required

Use disposable services and distinct test sources for physical, outer and
inner paths. Observe traffic at the receiver throughout transitions, including
new and established TCP, UDP, DNS and IPv6. Include cold boot, outer failure,
inner failure, automatic peer replacement, reconnect, deliberate disconnect,
owner restart and teardown. Check both loss modes and an independent active
neighbor. Confirm positive delivery before and after each negative interval
and account for receiver downtime separately from successful blocking.
