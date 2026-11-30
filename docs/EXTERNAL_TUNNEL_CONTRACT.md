# External tunnel integration boundary

> Archived integration notes: third-party names and identifiers have been
> anonymized. These placeholders are not installable package names, commands
> or a supported adapter contract. Current generic integration uses private
> NetworkManager and registered desktop workers.


The independent DE owns profile namespaces through its captured runtime token,
kernel identities and journal. Integration must preserve that ownership model.
An installed client or a successful kernel WireGuard fixture does not establish
external-provider compatibility.

The approved [per-desktop networking plan](NETWORK_ISOLATION.md) now requires
private network and DNS contexts for every managed desktop, including the main
account. Ordinary upstream VPN clients use DE-owned launch adapters without
forks or a mandatory new client protocol. The cooperative provider boundary
below is an optional extension, not the only integration path. The explicitly
enabled runtime now creates private network, resolver and service contexts for
main and child accounts before their ordinary session entry. All nine ordered
Home/Work combinations of stock WireGuard, OpenVPN and external_provider pass on Debian
and Ubuntu; see the [installed acceptance](VALIDATION_INSTALLED_FAMILY_NETWORKS.md).
This is acceptance of the packaged launch adapters, not implementation of the
optional cooperative API below or a claim about an unrelated external client.

## Current read-only inspection

The optional profile host provides `network-info`, reached from an active local
desktop through `pkexec /usr/libexec/karyo/desktop-network-info`. The fixed helper
accepts no arguments. The host derives the caller from its existing captured
peer and inspects only that caller's configured family under the ownership lock.

The version 1 response is marked `inspection_only`. It describes the actual
network namespace, the current child profile's captured resolver object, and
the family's physical forwarding peers. Namespace descriptors are pinned during
inspection and closed before returning JSON. A transition or retiring profile
produces an unavailable result rather than a partially updated context.

This is diagnostic metadata, not a provider lease or a mutation API. It exports
no descriptor and starts no desktop, resolver or VPN. Its tokens, interface names
and resolver endpoint must not be turned into provider authority. Descriptor
transfer, worker registration, revocation and provider cleanup remain required
before a client can integrate through the ownership contract below.

## Required ownership contract

The cooperative external integration still needs implementation and end-to-end
acceptance. The following describes the required boundary, not an already
shipped API. For ordinary upstream clients, DE-owned adapters must provide the
equivalent context and lifecycle without requiring client-side API changes:

- A privileged provider obtains the current context from the DE's owner, rather
  than reconstructing it from a username, interface glob or private journal path.
  Its peer identity and passed network descriptor must agree with the captured
  host or active child context. A directory name alone is insufficient.
- Context describes the owned namespace identity, current profile lifetime,
  physical forwarding peers and the existing private resolver object. It must
  not expose application credentials or permit the provider to choose another
  profile's routes or resolver.
- Every desktop's tunnel routing and guard preserve other desktops' independently
  owned physical carrier paths. The provider and DE must agree on routing/firewall
  ownership. Adding an accept rule to an unrelated nft base chain does not prove
  that another provider's later chain permits the packet.
- Each desktop's DNS remains attached to its captured private resolver object. A
  provider must not replace the host resolver or manufacture a legacy path to
  obtain another profile's DNS access.
- Disconnect and profile shutdown release provider-owned routes and DNS before
  the DE retires the namespace. Recovery preserves later changes made by another
  owner. Reconnect reacquires a current context instead of reusing stale token,
  interface or resolver identities.

The DE must preserve its token and captured-identity design. Blind legacy aliases,
renaming interfaces to satisfy the old client, broadening authorization or
silently replacing the external helper would not implement this contract.
The external client remains a separately maintained package input; this review
does not change its repository or import its network-manager implementation.

## Required ordinary acceptance

Use own temporary profiles/endpoints, without user credentials. On Debian and
Ubuntu, test the real released or explicitly rebuilt external application with
Home and Work together. Record both network identities, route selection, DNS
and successful private TCP/UDP payloads; include the selected Work exit-node
case. Keep the Home tunnel connection operational while Work retains its own
external_provider state and resolver. Then exercise normal disconnect, reconnect,
application exit and profile shutdown, checking original data/configuration and
owned cleanup. GUI/tray behavior and a normal authorization prompt need their
own observations. These gates remain open for a future cooperative external
provider. The stock-client adapter observations are recorded separately in the
installed acceptance and do not close an unimplemented API's gates. No security
test suite is required or claimed by this integration specification.
