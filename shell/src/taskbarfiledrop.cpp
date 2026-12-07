// SPDX-License-Identifier: GPL-3.0-or-later
#include "taskbarfiledrop.h"
#include <QDropEvent>
#include <QFileInfo>
#include <QMimeData>
#include <QMimeDatabase>
#include <QProcess>
#include <QStandardPaths>
#include <QTimer>
#include <QWidget>
#include <QWindow>
#include <QtWaylandClient/private/qwaylandwindow_p.h>
#include <QtWaylandClient/private/qwaylanddisplay_p.h>
#include <QtWaylandClient/private/qwaylandinputdevice_p.h>
#include <QtWaylandClient/private/qwaylanddatadevice_p.h>
#include <QtWaylandClient/private/qwaylanddataoffer_p.h>

// The private header declares this trivial accessor, but Qt 6.8 hides its
// out-of-line symbol. Supply the identical accessor locally, using the matching
// installed private headers. No Qt object fields or source actions are changed.
namespace QtWaylandClient {
Q_DECL_HIDDEN QWaylandDataOffer *QWaylandDataDevice::dragOffer() const
{
    return m_dragOffer.data();
}
}

namespace {
QString fileCode(const DesktopEntry &entry)
{
    QString result;
    for (const auto &arg : QProcess::splitCommand(entry.exec)) {
        if (arg == QLatin1String("%f") || arg == QLatin1String("%F")
            || arg == QLatin1String("%u") || arg == QLatin1String("%U")) {
            if (!result.isEmpty()) return {};
            result = arg;
        }
    }
    return result;
}
}

QStringList TaskbarFileDrop::arguments(const DesktopEntry &entry, const QList<QUrl> &urls)
{
    const auto code = fileCode(entry);
    const auto command = QProcess::splitCommand(entry.exec);
    if (urls.isEmpty() || urls.size() > 256 || code.isEmpty() || entry.mimeTypes.isEmpty()
        || command.isEmpty() || QStandardPaths::findExecutable(command.first()).isEmpty()
        || (!entry.tryExec.isEmpty() && QStandardPaths::findExecutable(entry.tryExec).isEmpty())
        || (entry.terminal && QStandardPaths::findExecutable(
            qEnvironmentVariable("TERMINAL", QStringLiteral("x-terminal-emulator"))).isEmpty()))
        return {};
    QMimeDatabase database;
    QStringList result;
    for (const auto &url : urls) {
        if (!url.isLocalFile() || !url.host().isEmpty() || url.hasQuery() || url.hasFragment()) return {};
        const auto path = url.toLocalFile();
        const QFileInfo file(path);
        if (!file.isAbsolute() || !file.exists() || (!file.isFile() && !file.isDir())) return {};
        // Do not read file contents on hover: staged/FUSE files may trigger transfers.
        const auto type = database.mimeTypeForFile(file, QMimeDatabase::MatchExtension);
        bool supported = false;
        for (const auto &declared : entry.mimeTypes)
            supported |= type.inherits(declared);
        if (!supported) return {};
        result.append(code.endsWith(QLatin1Char('u')) || code.endsWith(QLatin1Char('U'))
            ? QUrl::fromLocalFile(path).toString(QUrl::FullyEncoded) : path);
    }
    return result;
}

TaskbarFileDrop::TaskbarFileDrop(QWidget *panel, EntryAt entryAt)
    : QObject(panel), m_panel(panel), m_window(panel->windowHandle()), m_entryAt(std::move(entryAt))
{
    if (m_window) m_window->installEventFilter(this);
}

void TaskbarFileDrop::clear()
{
    ++m_revision;
    m_copyOffered = false;
    Q_EMIT feedbackCleared();
}

bool TaskbarFileDrop::eventFilter(QObject *watched, QEvent *event)
{
    if (watched != m_window) return false;
    if (event->type() == QEvent::DragLeave || event->type() == QEvent::Hide) {
        clear();
        return false;
    }
    if (event->type() != QEvent::DragEnter && event->type() != QEvent::DragMove
        && event->type() != QEvent::Drop) return false;
    auto *drop = static_cast<QDropEvent *>(event);
    auto *native = dynamic_cast<QtWaylandClient::QWaylandWindow *>(m_window->handle());
    auto *seat = native ? native->display()->currentInputDevice() : nullptr;
    QPointer<QtWaylandClient::QWaylandDataDevice> device = seat ? seat->dataDevice() : nullptr;
    auto *offer = device ? device->dragOffer() : nullptr;
    const auto entry = m_panel->isVisible() && m_panel->isEnabled()
        ? m_entryAt(drop->position().toPoint()) : std::nullopt;
    const auto args = entry && drop->possibleActions().testFlag(Qt::CopyAction)
        ? arguments(*entry, drop->mimeData()->urls()) : QStringList();
    if (event->type() == QEvent::Drop) {
        const bool accepted = m_copyOffered && !args.isEmpty();
        clear();
        if (!accepted) return false;
        drop->setDropAction(Qt::CopyAction);
        drop->accept();
        // Dispatch after Qt finishes the native offer. Never reuse a slot pointer
        // across a launch, which can publish new windows or rebuild the panel.
        QTimer::singleShot(0, this, [this, entry = *entry, args] {
            bool ok = true;
            if (fileCode(entry) == QLatin1String("%f") || fileCode(entry) == QLatin1String("%u")) {
                for (const auto &arg : args) ok = entry.launchWith({arg}) && ok;
            } else {
                ok = entry.launchWith(args);
            }
            if (!ok) Q_EMIT dispatchFailed(entry.name);
        });
        return true;
    }
    ++m_revision;
    if (event->type() == QEvent::DragEnter || args.isEmpty()) m_copyOffered = false;
    const bool eligible = !args.isEmpty() && offer && wl_proxy_get_version(
        reinterpret_cast<wl_proxy *>(offer->object())) >= 3;
    Q_EMIT feedbackChanged(drop->position().toPoint(), eligible);
    if (!eligible) return false;
    const auto revision = m_revision;
    auto *identity = offer->object();
    const auto serial = seat->serial();
    // Qt's accepted drag response advertises *all source actions*, including
    // Move. An external drop is finished even when its QWidget rejects Drop.
    // Keep Qt's response rejected and publish COPY ONLY after that response.
    // No Qt fork, source-action mutation or Move success is involved.
    QTimer::singleShot(0, this, [this, revision, device, identity, serial] {
        if (revision != m_revision || !device || !m_panel->isVisible()) return;
        auto *current = device->dragOffer();
        if (!current || current->object() != identity) return;
        current->set_actions(WL_DATA_DEVICE_MANAGER_DND_ACTION_COPY,
                             WL_DATA_DEVICE_MANAGER_DND_ACTION_COPY);
        current->accept(serial, QStringLiteral("text/uri-list"));
        auto *native = dynamic_cast<QtWaylandClient::QWaylandWindow *>(m_window->handle());
        if (native) native->display()->flushRequests();
        m_copyOffered = true;
    });
    return false;
}
