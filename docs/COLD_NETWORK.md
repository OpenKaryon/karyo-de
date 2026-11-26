# Cold private desktop networking

An explicitly enabled desktop runtime can prepare Home or a child desktop
without a physical default route or usable upstream DNS. The graphical login
still receives its own namespace, private service bus and resolver. No host
resolver or host network view is substituted. Package installation alone
continues to enable none of this runtime.

The opt-in networking unit orders after the local network target and resolver
service, without requesting or waiting for network-online.target. Carrier
availability belongs to bounded discovery rather than boot activation.

Initial physical discovery has an eight-second command bound. If it is
unavailable, the namespace has an empty private DNS seed and a captured nft
forward hook dropping traffic through its host veth in both directions. The
existing physical-connection UI can configure the host carrier through its
normal mediated operation. Upstream-dependent applications remain offline.

The ordinary carrier monitor retries discovery on its existing 15-second
schedule. Under the same configuration lock it captures the cold target,
creates the ordinary forwarding lease, and uses the journaled carrier/DNS
transition. The temporary drop table is removed only after both forwarding
and private DNS are acknowledged. Namespace and resolver identities survive
this attachment. Worker activation reports that it is waiting for a physical
uplink until the cold publication has completed; its existing positive
context schema is unchanged.

Cold create/remove receipts are recovered using their native table identities.
An unacknowledged creation or changed native resource is retained for review.
A partially attached scope reconstructs its forwarding owner after consumers
and DNS end, before retiring its cold barrier and namespace. A deletion applied
before its journal acknowledgement can be completed without recreating it.
Normal warm routing/DNS refresh continues to use the existing ownership model.

## Functional observations

Debian 13 and Ubuntu 26.04.1 disposable VMs ran
`profiles/tests/native_cold_network.py` against the changed source modules.
Two new ordinary accounts received real separate namespaces, private buses and
resolver processes with empty link DNS. Home then Work attached to a discovered
carrier without replacing those identities. Work's table deletion was
interrupted before journal acknowledgement and resumed through the normal
attachment operation. Each private resolver answered only its own fixture
domain; ordinary TCP and UDP exchanges passed against local owned endpoints.
Work remained usable after Home retired. Both runs removed the temporary
accounts and owned network resources and restored the host network/resolver
and firewall-table inventory.

The fixture preserves the SSH carrier and uses local host endpoint addresses.
It does not claim physical cable removal, a graphical offline login, a VPN
payload across an external carrier, or acceptance of a rebuilt live image.
Those observations remain separate image/session gates.

The selected model group also covers initial main/child entry, warm address
and gateway changes, private DNS, forwarding, journaled teardown and existing
consumer checks on both native-base SDKs. Native tests require root in the
explicit disposable VM hostnames; they do not run as part of ordinary CTest.


## Cold service activation wait

Explicit runtime enablement waits up to 90 seconds for each fixed systemd
activation command. It uses a separate command runner: ordinary kernel and
network commands retain their ten-second deadline, and nested shared budgets
still take the earlier deadline. Authorization, fixed unit order and publication
checks are unchanged.

An offline Workstation live boot exposed the old mismatch: the client stopped
waiting while the networking oneshot was still starting. The service then
finished, but the display manager's dependency job had already failed. A
read-only candidate fixture in that disposable live VM ran two independent
12-second oneshots. The original client timed out at 10.01 seconds while its
service subsequently completed; the candidate waited 12.15 seconds and observed
successful activation. Both temporary units were stopped. Installed production
files, runtime policy, accounts, routes and DNS were unchanged by that fixture.

A separate functional CTest exercises a slow successful child, alongside the
existing runtime-policy and shared-budget tests. This timing observation does
not establish successful cold graphical boot of the rebuilt image; that gate
must use the newly packaged source without an in-memory repair.


Main-login preparation or attachment failures retain their original traceback
in the profile controller's system journal. The PAM reply remains the same
generic failure and does not expose the internal exception to the login UI.
Inspect that original error before retrying a failed entry; a partial journal
receipt is not permission to remove or adopt unconfirmed resources. No request
packet or local-variable dump is written by this diagnostic.
