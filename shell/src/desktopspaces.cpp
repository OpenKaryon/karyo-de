// SPDX-License-Identifier: GPL-3.0-or-later
#include "desktopspaces.h"
#include "wayland-ext-workspace-v1-client-protocol.h"
#include "wayland-karyo-temporary-desktop-v1-client-protocol.h"
#include <QDir>
#include <QFile>
#include <QGuiApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QSaveFile>
#include <QStandardPaths>
#include <QTimer>
#include <QProcess>
#include <sys/socket.h>
#include <unistd.h>
#include <algorithm>
#include <cstring>
#include <wayland-client.h>

struct DesktopSpaceListeners {
    static void global(void *data, wl_registry *registry, uint32_t name, const char *interface, uint32_t) {
        auto *self = static_cast<DesktopSpaces *>(data);
        if (!qstrcmp(interface, karyo_temporary_desktop_manager_v1_interface.name)
                && !self->m_temporaryManager) {
            self->m_temporaryManager = static_cast<karyo_temporary_desktop_manager_v1 *>(
                wl_registry_bind(registry, name, &karyo_temporary_desktop_manager_v1_interface, 1));
            karyo_temporary_desktop_manager_v1_add_listener(self->m_temporaryManager, &temporary, self);
            return;
        }
        if (qstrcmp(interface, ext_workspace_manager_v1_interface.name) || self->m_manager)
            return;
        self->m_manager = static_cast<ext_workspace_manager_v1 *>(wl_registry_bind(registry, name, &ext_workspace_manager_v1_interface, 1));
        ext_workspace_manager_v1_add_listener(self->m_manager, &manager, self);
    }
    static void globalRemoved(void *, wl_registry *, uint32_t) {}
    static void group(void *data, ext_workspace_manager_v1 *, ext_workspace_group_handle_v1 *group) {
        auto *self = static_cast<DesktopSpaces *>(data);
        self->m_groups.insert(group, 0);
        ext_workspace_group_handle_v1_add_listener(group, &groups, self);
    }
    static void workspace(void *data, ext_workspace_manager_v1 *, ext_workspace_handle_v1 *workspace) {
        auto *self = static_cast<DesktopSpaces *>(data);
        self->m_items.insert(workspace, {++self->m_serial, {}});
        ext_workspace_handle_v1_add_listener(workspace, &workspaces, self);
    }
    static void done(void *data, ext_workspace_manager_v1 *) { static_cast<DesktopSpaces *>(data)->done(); }
    static void finished(void *data, ext_workspace_manager_v1 *manager) {
        auto *self = static_cast<DesktopSpaces *>(data);
        wl_proxy_destroy(reinterpret_cast<wl_proxy *>(manager));
        self->m_manager = nullptr;
        self->m_ready = false;
        Q_EMIT self->changed();
    }
    static void groupCapabilities(void *data, ext_workspace_group_handle_v1 *group, uint32_t caps) {
        auto *self = static_cast<DesktopSpaces *>(data);
        self->m_groups[group] = caps;
        if ((caps & 1) && !self->m_group) self->m_group = group;
    }
    static void output(void *, ext_workspace_group_handle_v1 *, wl_output *) {}
    static void membership(void *, ext_workspace_group_handle_v1 *, ext_workspace_handle_v1 *) {}
    static void groupRemoved(void *data, ext_workspace_group_handle_v1 *group) {
        auto *self = static_cast<DesktopSpaces *>(data);
        self->m_groups.remove(group);
        if (self->m_group == group) self->m_group = nullptr;
        ext_workspace_group_handle_v1_destroy(group);
    }
    static void id(void *data, ext_workspace_handle_v1 *workspace, const char *id) {
        static_cast<DesktopSpaces *>(data)->m_items[workspace].id = QString::fromUtf8(id);
    }
    static void snapshotBegin(void *data, karyo_temporary_desktop_manager_v1 *) {
        static_cast<DesktopSpaces *>(data)->m_pendingTemporary.clear();
    }
    static void snapshotWorkspace(void *data, karyo_temporary_desktop_manager_v1 *,
                                  const char *id, uint32_t temporary) {
        static_cast<DesktopSpaces *>(data)->m_pendingTemporary.insert(QString::fromUtf8(id), temporary != 0);
    }
    static void snapshotDone(void *data, karyo_temporary_desktop_manager_v1 *) {
        auto *self = static_cast<DesktopSpaces *>(data);
        self->m_temporary = self->m_pendingTemporary;
        self->m_metadataReady = true;
        self->updatePreferences();
        Q_EMIT self->changed();
    }
    static void name(void *data, ext_workspace_handle_v1 *workspace, const char *name) {
        static_cast<DesktopSpaces *>(data)->m_items[workspace].name = QString::fromUtf8(name);
    }
    static void coordinates(void *data, ext_workspace_handle_v1 *workspace, wl_array *coordinates) {
        if (coordinates->size >= sizeof(quint32))
            std::memcpy(&static_cast<DesktopSpaces *>(data)->m_items[workspace].coordinate, coordinates->data, sizeof(quint32));
    }
    static void state(void *data, ext_workspace_handle_v1 *workspace, uint32_t state) {
        static_cast<DesktopSpaces *>(data)->m_items[workspace].state = state;
    }
    static void capabilities(void *data, ext_workspace_handle_v1 *workspace, uint32_t caps) {
        static_cast<DesktopSpaces *>(data)->m_items[workspace].capabilities = caps;
    }
    static void removed(void *data, ext_workspace_handle_v1 *workspace) {
        static_cast<DesktopSpaces *>(data)->m_items.remove(workspace);
        ext_workspace_handle_v1_destroy(workspace);
    }
    static const wl_registry_listener registry;
    static const ext_workspace_manager_v1_listener manager;
    static const ext_workspace_group_handle_v1_listener groups;
    static const ext_workspace_handle_v1_listener workspaces;
    static const karyo_temporary_desktop_manager_v1_listener temporary;
};
const wl_registry_listener DesktopSpaceListeners::registry = {global, globalRemoved};
const ext_workspace_manager_v1_listener DesktopSpaceListeners::manager = {group, workspace, done, finished};
const ext_workspace_group_handle_v1_listener DesktopSpaceListeners::groups = {groupCapabilities, output, output, membership, membership, groupRemoved};
const ext_workspace_handle_v1_listener DesktopSpaceListeners::workspaces = {id, name, coordinates, state, capabilities, removed};
const karyo_temporary_desktop_manager_v1_listener DesktopSpaceListeners::temporary = {
    snapshotBegin, snapshotWorkspace, snapshotDone};

DesktopSpaces::DesktopSpaces(QObject *parent, const QString &configurationHelper) : QObject(parent),
    m_configurationHelper(configurationHelper.isEmpty() ? QStringLiteral(KARYO_SESSION_DESKTOPS) : configurationHelper) {
    auto *native = qGuiApp->nativeInterface<QNativeInterface::QWaylandApplication>();
    if (!native || !native->display()) return;
    m_display = native->display();
    ucred peer{}; socklen_t length = sizeof(peer);
    bool validPid = false;
    const auto pid = qEnvironmentVariableIntValue("LABWC_PID", &validPid);
    m_localConfiguration = validPid && pid > 1 && !qEnvironmentVariableIsEmpty("KARYO_LABWC_CONFIG")
        && getsockopt(wl_display_get_fd(m_display), SOL_SOCKET, SO_PEERCRED, &peer, &length) == 0
        && peer.pid == pid && peer.uid == getuid();
    m_registry = wl_display_get_registry(m_display);
    wl_registry_add_listener(m_registry, &DesktopSpaceListeners::registry, this);
}
DesktopSpaces::~DesktopSpaces() {
    if (m_temporaryManager) karyo_temporary_desktop_manager_v1_destroy(m_temporaryManager);
    for (auto *workspace : m_items.keys()) ext_workspace_handle_v1_destroy(workspace);
    for (auto *group : m_groups.keys()) ext_workspace_group_handle_v1_destroy(group);
    if (m_manager) { ext_workspace_manager_v1_stop(m_manager); wl_proxy_destroy(reinterpret_cast<wl_proxy *>(m_manager)); }
    if (m_registry) wl_registry_destroy(m_registry);
}
QList<DesktopSpaces::Entry> DesktopSpaces::entries() const {
    QList<Item> items = m_items.values();
    std::sort(items.begin(), items.end(), [](const Item &a, const Item &b) {
        return a.coordinate == b.coordinate ? a.token < b.token : a.coordinate < b.coordinate;
    });
    QList<Entry> result;
    for (const auto &item : items) result.append({item.token, item.name, bool(item.state & 1),
        bool(item.capabilities & 1), item.id, m_temporary.value(item.id)});
    return result;
}
bool DesktopSpaces::canCreate() const { return available() && ((m_group && (m_groups.value(m_group) & 1)) || m_localConfiguration) && !m_pending && m_items.size() < 32; }
bool DesktopSpaces::activate(quint64 token) {
    if (!available()) return false;
    for (auto it = m_items.constBegin(); it != m_items.constEnd(); ++it) {
        if (it->token == token && (it->capabilities & 1)) {
            ext_workspace_handle_v1_activate(it.key());
            ext_workspace_manager_v1_commit(m_manager);
            wl_display_flush(m_display);
            return true;
        }
    }
    return false;
}
bool DesktopSpaces::create(const QString &name) {
    if (!canCreate() || name.trimmed().isEmpty() || name.size() > 80) return false;
    for (QChar c : name) if (!c.isPrint()) return false;
    const auto serial = ++m_createSerial;
    m_pending = true;
    m_pendingCount = m_items.size();
    m_error.clear();
    if (m_group && (m_groups.value(m_group) & 1)) {
        ext_workspace_group_handle_v1_create_workspace(m_group, name.toUtf8().constData());
        ext_workspace_manager_v1_commit(m_manager);
        wl_display_flush(m_display);
    } else {
        auto *process = new QProcess(this);
        connect(process, &QProcess::errorOccurred, this, [this, process] {
            m_pending = false; m_error = tr("Could not update this session's desktops.");
            process->deleteLater(); Q_EMIT changed();
        });
        connect(process, &QProcess::finished, this, [this, process](int code, QProcess::ExitStatus status) {
            if (code || status != QProcess::NormalExit) {
                m_pending = false; m_error = tr("Could not update this session's desktops."); Q_EMIT changed();
            }
            process->deleteLater();
        });
        process->start(m_configurationHelper, {QStringLiteral("--append"), name});
    }
    QTimer::singleShot(5000, this, [this, serial] {
        if (!m_pending || serial != m_createSerial) return;
        m_pending = false;
        m_error = tr("The compositor did not confirm the new desktop.");
        Q_EMIT changed();
    });
    return true;
}
void DesktopSpaces::saveNames(const QStringList &names) {
    QJsonArray array;
    for (const QString &name : names) {
        if (name.trimmed().isEmpty() || name.size() > 80) return;
        for (QChar c : name) if (!c.isPrint()) return;
        array.append(name);
    }
    if (array.isEmpty() || array.size() > 32) return;
    const auto directory = QStandardPaths::writableLocation(QStandardPaths::GenericConfigLocation) + QStringLiteral("/karyo");
    QSaveFile file(directory + QStringLiteral("/desktops.json"));
    const auto bytes = QJsonDocument(array).toJson();
    if (!QDir().mkpath(directory) || !file.open(QIODevice::WriteOnly)) {
        m_error = tr("Could not save desktop names."); return;
    }
    file.setPermissions(QFile::ReadOwner | QFile::WriteOwner);
    if (file.write(bytes) != bytes.size() || !file.commit()) {
        m_error = tr("Could not save desktop names."); return;
    }
    m_savedNames = names;
    m_error.clear();
}
void DesktopSpaces::updatePreferences() {
    if (!m_ready) return;
    QStringList names;
    for (const auto &entry : entries()) {
        // Metadata and ext-workspace batches can arrive in either order.
        // Persist only after the compositor identifies every entry's lifetime.
        if (m_temporaryManager && (!m_metadataReady || entry.id.isEmpty()
                                  || !m_temporary.contains(entry.id))) return;
        if (!entry.temporary) names.append(entry.name);
    }
    if (!m_namesObserved) {
        m_savedNames = names; // Initial observation must not rewrite preferences.
        m_namesObserved = true;
    } else if (names != m_savedNames) saveNames(names);
}
void DesktopSpaces::done() {
    if (m_pending && m_items.size() > m_pendingCount) m_pending = false;
    m_ready = true;
    updatePreferences();
    Q_EMIT changed();
}
