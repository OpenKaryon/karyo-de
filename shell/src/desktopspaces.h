// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <QObject>
#include <QHash>
#include <QList>
#include <QStringList>
#include <limits>
struct wl_registry;
struct wl_display;
struct ext_workspace_manager_v1;
struct ext_workspace_group_handle_v1;
struct ext_workspace_handle_v1;
struct karyo_temporary_desktop_manager_v1;

// Native compositor workspaces are window desktops inside one Karyo workspace.
class DesktopSpaces : public QObject {
    Q_OBJECT
public:
    struct Entry {
        quint64 token;
        QString name;
        bool active;
        bool canActivate;
        QString id;
        bool temporary = false;
    };
    explicit DesktopSpaces(QObject *parent = nullptr, const QString &configurationHelper = {});
    ~DesktopSpaces() override;
    QList<Entry> entries() const;
    bool available() const { return m_ready && m_manager; }
    bool canCreate() const;
    bool create(const QString &name);
    bool activate(quint64 token);
    QString error() const { return m_error; }
Q_SIGNALS:
    void changed();
private:
    friend struct DesktopSpaceListeners;
    struct Item {
        quint64 token;
        QString name;
        quint32 coordinate = std::numeric_limits<quint32>::max();
        quint32 state = 0;
        quint32 capabilities = 0;
        QString id;
    };
    void done();
    void updatePreferences();
    void saveNames(const QStringList &names);
    QString m_configurationHelper;
    bool m_localConfiguration = false;
    wl_display *m_display = nullptr;
    wl_registry *m_registry = nullptr;
    ext_workspace_manager_v1 *m_manager = nullptr;
    ext_workspace_group_handle_v1 *m_group = nullptr;
    karyo_temporary_desktop_manager_v1 *m_temporaryManager = nullptr;
    QHash<QString, bool> m_temporary;
    QHash<QString, bool> m_pendingTemporary;
    QHash<ext_workspace_handle_v1 *, Item> m_items;
    QHash<ext_workspace_group_handle_v1 *, quint32> m_groups;
    quint64 m_serial = 0;
    quint64 m_createSerial = 0;
    QStringList m_savedNames;
    QString m_error;
    int m_pendingCount = 0;
    bool m_ready = false;
    bool m_metadataReady = false;
    bool m_namesObserved = false;
    bool m_pending = false;
};
