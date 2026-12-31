// SPDX-License-Identifier: GPL-3.0-or-later
#include "integrations.h"
#include "taskbar.h"
#include "workspacemenu.h"
#include "workspaceopening.h"
#include "taskbarfiledrop.h"
#include <QRegularExpression>
#include <QInputDialog>

#include <karyo/ui/appstyle.h>
#include "buttons.h"
#include "keyboardlayout.h"
#include "layersurface.h"
#include "networkstatus.h"
#include "profilecontrol.h"
#include "desktopspaces.h"
#include "temporarydesktopmenu.h"
#include "launcherbadges.h"
#include "notify/notificationbanner.h"
#include "notify/notificationcenter.h"
#include "notify/notificationserver.h"
#include "quick/quicksettings.h"
#include "start/startmenu.h"
#include "toplevels.h"
#include "trayflyout.h"

#include <karyo/ui/icons.h>
#include <karyo/ui/menu.h>
#include <karyo/ui/theme.h>

#include <QApplication>
#include <QContextMenuEvent>
#include <QDir>
#include <QCheckBox>
#include <QComboBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QFormLayout>
#include <QIcon>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QToolButton>
#include <QVBoxLayout>
#include <QJsonArray>
#include <QJsonObject>
#include <QLocale>
#include <QLoggingCategory>
#include <QMenu>
#include <QMouseEvent>
#include <QMessageBox>
#include <QPainter>
#include <QScreen>
#include <QSettings>
#include <QWindow>

#include <algorithm>

namespace Ui = Karyo::Ui;

namespace {

Q_LOGGING_CATEGORY(taskbarInteraction, "karyo.shell.taskbar", QtWarningMsg)

constexpr int BarHeight = 48;
constexpr int Gap = 4;
constexpr int SidePadding = 12;

// Matches the dock of KaryonShell.dc.html; missing apps are skipped.
const QStringList DefaultPinned = {
    QStringLiteral("karyo-files.desktop"),        QStringLiteral("chromium.desktop"),
    QStringLiteral("karyo-appcenter.desktop"),
    QStringLiteral("karyo-terminal.desktop"), QStringLiteral("openkaryon-terminal.desktop"), QStringLiteral("karyo-editor.desktop"), QStringLiteral("openkaryon-editor.desktop"),
    QStringLiteral("rstudio.desktop"),            QStringLiteral("openkaryon-appcenter.desktop"),
    QStringLiteral("karyo-monitor.desktop"), QStringLiteral("openkaryon-monitor.desktop"), QStringLiteral("openkaryon-settings.desktop"),
};

QSettings shellSettings()
{
    return QSettings(QSettings::NativeFormat, QSettings::UserScope, QStringLiteral("openkaryon"),
                     QStringLiteral("shell"));
}

// The desktops button wears an app tile, like the apps next to it.
AppStyle desktopsStyle(bool inner = false)
{
    AppStyle style;
    style.glyph = inner ? QStringLiteral("layout-grid") : QStringLiteral("layers");
    style.tile = Ui::sage(200);
    style.ink = Ui::sage(800);
    return style;
}

// The session's XKB layout at this group, shown as EN, RU, DE...
QString layoutCode(int group)
{
    const QStringList layouts = qEnvironmentVariable("XKB_DEFAULT_LAYOUT").split(QLatin1Char(','));
    QString layout = layouts.value(group, layouts.value(0)).trimmed();
    if (layout.isEmpty() || layout == QLatin1String("us") || layout == QLatin1String("gb"))
        return QStringLiteral("EN");
    return layout.left(2).toUpper();
}

} // namespace

Taskbar::Taskbar(QScreen *screen, ToplevelManager *toplevels, TrayHost *tray,
                 NetworkStatus *network, AppIndex *apps, NotificationServer *notifications,
                 NightLight *nightLight, ProfileControl *profiles, LauncherBadges *badges)
    : QWidget(nullptr, Qt::FramelessWindowHint)
    , m_toplevels(toplevels)
    , m_network(network)
    , m_apps(apps)
    , m_notifications(notifications)
    , m_nightLight(nightLight)
    , m_profiles(profiles)
    , m_spaces(new DesktopSpaces(this))
    , m_badges(badges)
    , m_start(new StartButton(this))
    , m_desktops(new DockButton(desktopsStyle(), this))
    , m_innerDesktops(new DockButton(desktopsStyle(true), this))
    , m_chevron(new GlyphButton(QStringLiteral("chevron-up"), 16, QSize(32, 40), 6, this))
    , m_language(new LanguageButton(this))
    , m_quick(new QuickButton(this))
    , m_clock(new ClockButton(this))
    , m_trayFlyout(new TrayFlyout(tray, this))
{
    setAttribute(Qt::WA_TranslucentBackground);
    setWindowTitle(QStringLiteral("karyo-taskbar"));
    // Native hover and copy-only Open With share the window drag stream.
    setAcceptDrops(true);
    LayerSurface::configure(this, screen, LayerSurface::LayerTop,
                            LayerSurface::AnchorBottom | LayerSurface::AnchorLeft
                                | LayerSurface::AnchorRight,
                            BarHeight);
    auto *fileDrop = new TaskbarFileDrop(this, [this](QPoint position) -> std::optional<DesktopEntry> {
        for (const auto &slot : m_slots) {
            if (slot.button && slot.button->isVisible() && slot.button->isEnabled()
                && slot.button->geometry().contains(position)) return slot.entry;
        }
        return std::nullopt;
    });
    m_fileDrop = fileDrop;
    connect(fileDrop, &TaskbarFileDrop::feedbackChanged, this, [this](QPoint position, bool accepts) {
        for (const auto &slot : m_slots) {
            if (!slot.button) continue;
            const bool over = slot.button->isVisible() && slot.button->isEnabled()
                && slot.button->geometry().contains(position);
            slot.button->setFileDropState(!over ? DockButton::FileDropState::None
                : accepts ? DockButton::FileDropState::Accept : DockButton::FileDropState::Reject);
        }
    });
    connect(fileDrop, &TaskbarFileDrop::feedbackCleared, this, [this] {
        for (const auto &slot : m_slots)
            if (slot.button) slot.button->setFileDropState(DockButton::FileDropState::None);
    });
    connect(fileDrop, &TaskbarFileDrop::dispatchFailed, this, [this](const QString &name) {
        auto *message = new QMessageBox(QMessageBox::Warning, tr("Open file"),
            tr("Could not start %1 to open the dropped files.").arg(name), QMessageBox::Ok, this);
        message->setAttribute(Qt::WA_DeleteOnClose);
        message->open();
    });
    setFixedHeight(BarHeight);
    resize(screen->size().width(), BarHeight);

    m_start->setHint(tr("Start"));
    m_desktops->setHint(tr("Workspaces (Ctrl+Alt+Left/Right)"));
    // Isolated user desktops are an optional system integration.
    m_desktops->setVisible(m_profiles->available());
    m_innerDesktops->setHint(tr("Desktops (Win+Tab)"));
    m_innerDesktops->hide();
    connect(m_spaces, &DesktopSpaces::changed, this, [this] {
        m_innerDesktops->setVisible(m_spaces->available());
        for (const auto &entry : m_spaces->entries())
            if (entry.active) m_innerDesktops->setHint(tr("Desktop: %1 (Win+Tab)").arg(entry.name));
        layoutButtons();
    });
    connect(m_innerDesktops, &QAbstractButton::clicked, this, &Taskbar::showInnerDesktops);
    m_chevron->setHint(tr("Show hidden icons"));
    // The active layout: Alt+Shift and the like switch it, and labwc keeps one
    // per window where configured.
    auto *keyboardLayout = new KeyboardLayout(this);
    auto showLayout = [this](int group) {
        const QString code = layoutCode(group);
        m_language->setCode(code);
        const QLocale layoutLocale(code.toLower());
        m_language->setHint(tr("Input language: %1")
                                .arg(layoutLocale.language() == QLocale::English
                                         ? QLocale::languageToString(QLocale::English)
                                         : layoutLocale.nativeLanguageName()));
    };
    connect(keyboardLayout, &KeyboardLayout::groupChanged, this, showLayout);
    m_language->setEnabled(keyboardLayout->canCycle());
    connect(keyboardLayout, &KeyboardLayout::availabilityChanged, m_language, &QWidget::setEnabled);
    connect(m_language, &QAbstractButton::clicked, keyboardLayout, &KeyboardLayout::cycle);
    showLayout(keyboardLayout->group());
    m_quick->setHint(tr("Quick settings"));

    m_start->installEventFilter(this);
    connect(m_start, &QAbstractButton::clicked, this, [this] {
        qCDebug(taskbarInteraction) << "start-clicked";
        toggleStart();
    });
    connect(m_desktops, &QAbstractButton::clicked, this, &Taskbar::showDesktopsMenu);
    connect(m_quick, &QAbstractButton::clicked, this, [this] { toggleQuickSettings(); });
    connect(m_quick, &QWidget::customContextMenuRequested, this, [this](const QPoint &pos) {
        auto *menu = new QMenu(m_quick);
        Ui::styleMenu(menu);
        connect(menu, &QMenu::aboutToHide, menu, &QObject::deleteLater);
        menu->addAction(tr("Network settings"), this, [] {
            Integrations::openSettings(true);
        });
        menu->popup(m_quick->mapToGlobal(pos));
    });
    connect(m_clock, &QAbstractButton::clicked, this, &Taskbar::toggleNotificationCenter);

    // New notifications: the count on the clock, and a banner above the tray
    // unless the Notification center is open.
    auto updateCount = [this] { m_clock->setNotificationCount(int(m_notifications->notifications().size())); };
    connect(m_notifications, &NotificationServer::changed, this, updateCount);
    updateCount();
    m_banner = new NotificationBanner(m_notifications, screen);
    connect(m_notifications, &NotificationServer::bannerRequested, this, [this](const Notification &n) {
        if (!m_notificationCenter)
            m_banner->showNotification(n);
    });
    connect(m_chevron, &QAbstractButton::clicked, this, [this] {
        if (m_trayFlyout->isVisible())
            m_trayFlyout->close();
        else
            m_trayFlyout->popupAbove(m_chevron);
    });
    connect(m_trayFlyout, &TrayFlyout::networkRequested, this,
            [this] { toggleQuickSettings(true); }, Qt::QueuedConnection);
    m_trayFlyout->installEventFilter(this);
    // The clock widens with the time and the notification badge.
    m_clock->installEventFilter(this);

    auto updateNetwork = [this] {
        m_quick->setNetworkGlyph(m_network->glyph(), m_network->isConnected());
    };
    connect(m_network, &NetworkStatus::changed, this, updateNetwork);
    updateNetwork();

    connect(m_badges, &LauncherBadges::changed, this, &Taskbar::syncAttention);
    loadPinned();
    connect(m_toplevels, &ToplevelManager::toplevelAdded, this, &Taskbar::syncWindows);
    connect(m_toplevels, &ToplevelManager::toplevelRemoved, this, &Taskbar::syncWindows);
    connect(m_toplevels, &ToplevelManager::toplevelChanged, this, &Taskbar::syncWindows);
    syncWindows();

    readOptions();
    connect(Ui::ThemeNotifier::instance(), &Ui::ThemeNotifier::configurationChanged, this,
            [this](const QString &name) {
                if (name == QLatin1String("shell") || name == QLatin1String("desktop"))
                    readOptions();
            });
    connect(Ui::ThemeNotifier::instance(), &Ui::ThemeNotifier::changed, this, [this] {
        const auto children = findChildren<QWidget *>();
        for (QWidget *child : children)
            child->update();
        update();
    });
}

Taskbar::~Taskbar()
{
    // Stop native feedback before QWidget tears down the window and our slots.
    delete findChild<TaskbarFileDrop *>();
    // These layer-shell toplevels have no QWidget parent. Shared service/model
    // objects belong to the application and deliberately survive this panel.
    delete m_startMenu.data();
    delete m_quickSettings.data();
    delete m_notificationCenter.data();
    delete m_banner;
}

void Taskbar::hideForOutputLoss()
{
    hide();
    for (const auto &flyout : { m_startMenu, m_quickSettings, m_notificationCenter }) {
        if (flyout)
            flyout->hide();
    }
    m_trayFlyout->hide();
    m_banner->hide();
    for (auto *menu : findChildren<QMenu *>())
        menu->close();
    for (auto *dialog : findChildren<QDialog *>())
        dialog->reject();
}

void Taskbar::readOptions()
{
    const QSettings shell = shellSettings();
    m_alignLeft = shell.value(QStringLiteral("Taskbar/alignment")).toString() == QLatin1String("left");
    m_language->setVisible(shell.value(QStringLiteral("Taskbar/showLanguage"), true).toBool());
    const QSettings desktop(QSettings::NativeFormat, QSettings::UserScope, QStringLiteral("openkaryon"),
                            QStringLiteral("desktop"));
    m_opaque = !desktop.value(QStringLiteral("Appearance/transparency"), true).toBool();
    layoutButtons();
    update();
}

void Taskbar::loadPinned()
{
    QSettings settings = shellSettings();
    const auto key = QStringLiteral("Taskbar/pinned");
    const bool saved = settings.contains(key);
    const QStringList ids = settings.value(key, DefaultPinned).toStringList();
    for (const QString &id : ids) {
        if (id.isEmpty() || m_pinnedIds.contains(id))
            continue;
        auto entry = DesktopEntry::find(id);
        if (!entry) {
            // Preserve explicit pins across upgrades. Defaults include optional aliases.
            if (saved) {
                m_absentPins.append(id);
                m_pinnedIds.append(id);
            }
            continue;
        }
        m_pinnedIds.append(entry->id);
        Slot slot;
        slot.entry = entry;
        slot.pinned = true;
        m_slots.append(slot);
        m_slots.last().button = createButton(m_slots.last());
    }
}

void Taskbar::savePinned()
{
    QStringList present;
    for (const Slot &slot : std::as_const(m_slots)) {
        if (slot.pinned && slot.entry && !present.contains(slot.entry->id))
            present.append(slot.entry->id);
    }
    m_absentPins.removeIf([&](const QString &id) { return present.contains(id); });
    // Absent pins keep their places; the apps on the taskbar fill the others in order.
    QStringList ids;
    qsizetype next = 0;
    for (const QString &id : std::as_const(m_pinnedIds)) {
        if (m_absentPins.contains(id))
            ids.append(id);
        else if (next < present.size() && present.contains(id))
            ids.append(present.at(next++));
    }
    ids += present.mid(next);
    m_pinnedIds = ids;
    QSettings settings = shellSettings();
    settings.setValue(QStringLiteral("Taskbar/pinned"), ids);
}

bool Taskbar::isAppPinned(const QString &id) const
{
    return std::any_of(m_slots.cbegin(), m_slots.cend(),
                       [&](const Slot &slot) { return slot.pinned && slot.entry && slot.entry->id == id; });
}

void Taskbar::setAppPinned(const QString &id, bool pinned)
{
    // An intentional unpin also forgets a pin that is absent right now.
    const bool forgotten = !pinned && m_absentPins.removeAll(id) > 0;
    for (Slot &slot : m_slots) {
        if (slot.entry && slot.entry->id == id) {
            slot.pinned = pinned;
            savePinned();
            syncWindows();
            return;
        }
    }
    if (!pinned) {
        if (forgotten)
            savePinned();
        return;
    }
    // Not on the taskbar yet: pinned after the others.
    auto entry = DesktopEntry::find(id);
    if (!entry)
        return;
    Slot slot;
    slot.entry = entry;
    slot.pinned = true;
    m_slots.append(slot);
    m_slots.last().button = createButton(m_slots.last());
    savePinned();
    syncWindows();
}

DockButton *Taskbar::createButton(Slot &slot)
{
    const AppStyle style = slot.entry ? AppStyle::forEntry(*slot.entry)
        : AppStyle::fallback(slot.viewerHint.isEmpty() ? slot.appId : slot.viewerHint);
    auto *button = new DockButton(style, this);
    if (slot.viewer != Toplevel::Viewer::Unknown) {
        button->setGuestIndicator(true);
        button->setHint(slot.viewerHint);
    } else {
        button->setHint(slot.entry ? slot.entry->name : slot.appId);
    }
    button->setContextMenuPolicy(Qt::CustomContextMenu);
    button->installEventFilter(this);
    connect(button, &QAbstractButton::clicked, this, [this, button] {
        Slot *slot = slotForButton(button);
        qCDebug(taskbarInteraction) << "dock-clicked" << bool(slot);
        if (slot)
            activateSlot(*slot);
    });
    connect(button, &DockButton::fileDragHovered, this, [this, button] {
        const Slot *slot = slotForButton(button);
        if (!slot)
            return;
        QPointer<Toplevel> recent;
        for (const auto &window : slot->windows) {
            if (window && (!recent || window->activationSerial() > recent->activationSerial()))
                recent = window;
        }
        // Unlike a click, drag hover must never minimize an active window,
        // cycle through a group or dispatch a new application instance.
        if (recent && (!recent->isActive() || recent->isMinimized()))
            recent->activateWindow();
    });
    connect(button, &QWidget::customContextMenuRequested, this, [this, button](const QPoint &pos) {
        if (Slot *s = slotForButton(button))
            showSlotMenu(*s, button->mapToGlobal(pos));
    });
    button->show();
    return button;
}

Taskbar::Slot *Taskbar::slotForButton(QObject *button)
{
    for (Slot &slot : m_slots) {
        if (slot.button == button)
            return &slot;
    }
    return nullptr;
}

void Taskbar::syncWindows()
{
    for (Slot &slot : m_slots)
        slot.windows.clear();

    for (Toplevel *toplevel : m_toplevels->toplevels()) {
        Slot *owner = nullptr;
        for (Slot &slot : m_slots) {
            if (slot.viewer != toplevel->viewer())
                continue;
            const bool matches = slot.entry ? slot.entry->matchesAppId(toplevel->appId())
                                            : slot.appId == toplevel->appId();
            if (matches) {
                owner = &slot;
                break;
            }
        }
        if (!owner) {
            // Guest surfaces never acquire the launch, pin or file-drop
            // actions of a matching application installed on the host.
            const auto entry = toplevel->viewer() == Toplevel::Viewer::Unknown
                ? DesktopEntry::forAppId(toplevel->appId()) : std::nullopt;
            if (entry) {
                for (Slot &slot : m_slots) {
                    if (slot.entry && slot.entry->id == entry->id) {
                        owner = &slot;
                        break;
                    }
                }
            }
            if (!owner) {
                // Running but not pinned: appended after the pinned apps.
                Slot slot;
                slot.entry = entry;
                slot.appId = toplevel->appId();
                slot.viewer = toplevel->viewer();
                if (slot.viewer != Toplevel::Viewer::Unknown) {
                    const QString os = slot.viewer == Toplevel::Viewer::Linux
                        ? QStringLiteral("Linux") : QStringLiteral("Windows");
                    const auto suffix = QStringLiteral(" · ") + os;
                    auto label = toplevel->title().simplified();
                    if (label.endsWith(suffix))
                        label.chop(suffix.size());
                    slot.viewerHint = (label.isEmpty() ? tr("Guest") : label.left(60)) + suffix;
                }
                m_slots.append(slot);
                owner = &m_slots.last();
                owner->button = createButton(*owner);
            }
        }
        owner->windows.append(toplevel);
        // Start lists the apps used lately: each window counts once, when its app is known.
        if (owner->entry && !toplevel->property("karyoNoted").toBool()) {
            toplevel->setProperty("karyoNoted", true);
            m_apps->noteUsed(owner->entry->id);
        }
    }

    for (qsizetype i = m_slots.size() - 1; i >= 0; --i) {
        Slot &slot = m_slots[i];
        if (!slot.pinned && slot.windows.isEmpty()) {
            slot.button->deleteLater();
            m_slots.removeAt(i);
            continue;
        }
        DockButton::State state = DockButton::State::Idle;
        for (const auto &window : std::as_const(slot.windows)) {
            if (!window)
                continue;
            state = DockButton::State::Running;
            if (window->isActive() && !window->isMinimized()) {
                state = DockButton::State::Focused;
                break;
            }
        }
        slot.button->setState(state);
    }
    syncAttention();
    layoutButtons();
}

void Taskbar::syncAttention()
{
    const auto badges = m_badges->badges();
    for (auto &slot : m_slots) {
        if (slot.viewer != Toplevel::Viewer::Unknown)
            continue;
        bool attention = false;
        int count = 0;
        for (auto it = badges.constBegin(); it != badges.constEnd(); ++it) {
            const auto &id = it.key();
            const auto appId = id.left(id.size() - 8); // Canonical .desktop suffix.
            if (slot.entry ? slot.entry->matchesAppId(id)
                           : (slot.appId.compare(appId, Qt::CaseInsensitive) == 0
                              || slot.appId.compare(id, Qt::CaseInsensitive) == 0)) {
                attention = true;
                count = qMax(count, it.value());
            }
        }
        slot.button->setBadge(count, attention);
    }
}

void Taskbar::activateSlot(Slot &slot)
{
    QList<Toplevel *> windows;
    for (const auto &window : std::as_const(slot.windows)) {
        if (window)
            windows.append(window);
    }
    qCDebug(taskbarInteraction) << "slot-selected" << slot.pinned
                              << bool(slot.entry) << windows.size();
    if (windows.isEmpty()) {
        if (slot.entry) {
            const bool launched = slot.entry->launch();
            qCDebug(taskbarInteraction) << "dock-dispatch" << launched;
        }
        return;
    }
    std::sort(windows.begin(), windows.end(), [](Toplevel *a, Toplevel *b) {
        return a->activationSerial() > b->activationSerial();
    });
    Toplevel *active = nullptr;
    for (Toplevel *window : std::as_const(windows)) {
        if (window->isActive() && !window->isMinimized())
            active = window;
    }
    qCDebug(taskbarInteraction) << "slot-window-state" << bool(active)
                              << windows.first()->isMinimized();
    if (active && windows.size() == 1) {
        qCDebug(taskbarInteraction) << "dock-minimize";
        // A second click on the focused app minimizes it.
        active->minimizeWindow();
    } else if (active) {
        // Several windows: cycle to the least recently used one.
        qCDebug(taskbarInteraction) << "dock-cycle";
        windows.last()->activateWindow();
    } else {
        qCDebug(taskbarInteraction) << "dock-activate";
        windows.first()->activateWindow();
    }
}

void Taskbar::showSlotMenu(Slot &slot, const QPoint &globalPos)
{
    slot.button->resetPointerState();
    auto *menu = new QMenu(this);
    connect(menu, &QMenu::aboutToHide, slot.button, &ShellButton::resetPointerState);
    menu->setAttribute(Qt::WA_DeleteOnClose);
    Ui::styleMenu(menu);
    DockButton *button = slot.button;

    if (slot.entry) {
        const DesktopEntry entry = *slot.entry;
        menu->addAction(slot.windows.isEmpty() ? tr("Open") : tr("New window"),
                        [entry] { entry.launch(); });
        menu->addAction(slot.pinned ? tr("Unpin from taskbar") : tr("Pin to taskbar"), this,
                        [this, button] {
                            Slot *s = slotForButton(button);
                            if (!s)
                                return;
                            s->pinned = !s->pinned;
                            savePinned();
                            syncWindows();
                        });
    }
    if (!slot.windows.isEmpty()) {
        menu->addSeparator();
        menu->addAction(slot.windows.size() > 1 ? tr("Close all windows") : tr("Close window"), this,
                        [this, button] {
                            Slot *s = slotForButton(button);
                            if (!s)
                                return;
                            for (const auto &window : std::as_const(s->windows)) {
                                if (window)
                                    window->closeWindow();
                            }
                        });
    }
    menu->popup(globalPos);
}

void Taskbar::toggleFlyout(QPointer<Flyout> &flyout, const QList<QWidget *> &buttons,
                           const std::function<Flyout *()> &create)
{
    if (flyout) {
        flyout->close();
        return;
    }
    flyout = create();
    flyout->setToggleWidgets(buttons);
    auto *shellButton = static_cast<ShellButton *>(buttons.first());
    shellButton->setHighlighted(true);
    connect(flyout, &QObject::destroyed, shellButton, [shellButton] { shellButton->setHighlighted(false); });
    flyout->show();
}

void Taskbar::showDesktopsMenu()
{
    if (m_desktopMenu) {
        m_desktopMenu->close();
        return;
    }
    auto *menu = new WorkspaceMenu(this);
    connect(menu, &WorkspaceMenu::renameRequested, this, [this](const QJsonObject &desktop) {
        if (m_profiles->changing())
            return;
        bool accepted = false;
        const QString label = QInputDialog::getText(this, tr("Rename workspace"),
            tr("Display name (the home folder is kept)"), QLineEdit::Normal,
            desktop.value(QStringLiteral("label")).toString(), &accepted).trimmed();
        if (!accepted || label.isEmpty() || m_profiles->changing())
            return;
        auto *job = m_profiles->rename(desktop.value(QStringLiteral("user")).toString(), label);
        connect(job, &ProfileCommand::finished, this, [this, job](ProfileCommand::Result result) {
            if (result != ProfileCommand::Success)
                QMessageBox::warning(this, tr("Could not rename workspace"), job->message());
        });
    });
    m_desktopMenu = menu;
    menu->setAttribute(Qt::WA_DeleteOnClose);
    Ui::styleMenu(menu);
    auto *loading = menu->addAction(tr("Loading workspaces…"));
    loading->setEnabled(false);
    auto *separator = menu->addSeparator();
    auto *add = menu->addAction(tr("Add workspace…"), this, &Taskbar::showAddDesktop);
    add->setEnabled(!m_profiles->changing());
    const auto place = [this, menu] {
        menu->adjustSize();
        menu->move(m_desktops->mapToGlobal(QPoint(0, -menu->sizeHint().height() - 6)));
    };
    auto *job = m_profiles->list();
    connect(job, &ProfileCommand::finished, menu, [=](ProfileCommand::Result result) {
        if (result != ProfileCommand::Success) {
            loading->setText(job->message());
        } else {
            menu->removeAction(loading);
            loading->deleteLater();
            for (const auto &value : job->response().array()) {
                const auto desktop = value.toObject();
                const auto user = desktop.value(QStringLiteral("user")).toString();
                auto text = desktop.value(QStringLiteral("label")).toString();
                if (!desktop.value(QStringLiteral("running")).toBool())
                    text += QStringLiteral(" · ") + tr("not started");
                auto *action = new QAction(text, menu);
                action->setData(desktop);
                action->setCheckable(true);
                action->setChecked(desktop.value(QStringLiteral("current")).toBool());
                action->setEnabled(!m_profiles->changing());
                connect(action, &QAction::triggered, this, [this, user, desktop] {
                    if (m_profiles->changing())
                        return;
                    auto *switching = m_profiles->switchTo(user);
                    if (WorkspaceOpening::needed(desktop))
                        new WorkspaceOpening::Transition(switching, desktop.value(QStringLiteral("label")).toString());
                    connect(switching, &ProfileCommand::finished, this, [this, switching](ProfileCommand::Result result) {
                        if (result == ProfileCommand::Success)
                            return;
                        auto *error = new QMessageBox(QMessageBox::Warning, tr("Could not switch workspace"),
                            switching->message(), QMessageBox::Ok, this);
                        error->setAttribute(Qt::WA_DeleteOnClose);
                        error->open();
                    });
                });
                menu->insertAction(separator, action);
            }
        }
        place();
    });
    menu->popup(m_desktops->mapToGlobal(QPoint(0, -menu->sizeHint().height() - 6)));
}

void Taskbar::showInnerDesktops()
{
    auto *menu = new QMenu(this);
    menu->setAttribute(Qt::WA_DeleteOnClose);
    Ui::styleMenu(menu);
    QList<QPair<QString, QString>> temporary;
    for (const auto &entry : m_spaces->entries()) {
        auto *action = menu->addAction(entry.name);
        action->setCheckable(true);
        action->setChecked(entry.active);
        action->setEnabled(entry.canActivate);
        connect(action, &QAction::triggered, this, [this, token=entry.token] { m_spaces->activate(token); });
        if (entry.temporary) temporary.append({entry.id, entry.name});
    }
    if (!temporary.isEmpty()) {
        menu->addSeparator();
        TemporaryDesktopMenu::append(menu, temporary);
    }
    if (!m_spaces->error().isEmpty()) menu->addAction(m_spaces->error())->setEnabled(false);
    menu->addSeparator();
    auto *create = menu->addAction(tr("Add desktop…"), this, [this] {
        bool accepted = false;
        const QString name = QInputDialog::getText(this, tr("Add desktop"), tr("Desktop name"),
            QLineEdit::Normal, tr("Desktop %1").arg(m_spaces->entries().size()+1), &accepted).trimmed();
        if (accepted && !m_spaces->create(name))
            QMessageBox::warning(this, tr("Could not add desktop"), tr("Enter a name of at most 80 printable characters."));
    });
    create->setEnabled(m_spaces->canCreate());
    menu->popup(m_innerDesktops->mapToGlobal(QPoint(0, -menu->sizeHint().height()-6)));
}

void Taskbar::showAddDesktop()
{
    auto *dialog = new QDialog(this);
    dialog->setAttribute(Qt::WA_DeleteOnClose);
    dialog->setWindowTitle(tr("Add workspace"));
    dialog->setMinimumWidth(420);
    auto *layout = new QVBoxLayout(dialog);
    auto *fields = new QWidget(dialog);
    auto *form = new QFormLayout(fields);
    form->setContentsMargins(0, 0, 0, 0);
    layout->addWidget(fields);
    auto *name = new QLineEdit(dialog);
    name->setMaxLength(80);
    name->setPlaceholderText(tr("Lab"));
    form->addRow(tr("Workspace display name"), name);
    auto *homeName = new QLineEdit(dialog);
    homeName->setMaxLength(31);
    homeName->setPlaceholderText(tr("Automatic, or choose a name"));
    form->addRow(tr("Home folder name (/home/…)"), homeName);
    auto *protect = new QCheckBox(tr("Require a password each time"), dialog);
    form->addRow(protect);
    auto *mode = new QComboBox(dialog);
    mode->addItem(tr("Use the owner password"), QStringLiteral("home"));
    mode->addItem(tr("Use a separate password"), QStringLiteral("separate"));
    form->addRow(tr("Password source"), mode);
    auto *encrypt = new QCheckBox(tr("Encrypt home with the workspace password"), dialog);
    form->addRow(encrypt);
    auto *leave = new QComboBox(dialog);
    leave->addItem(tr("Keep applications and VPN running"), QStringLiteral("keep"));
    leave->addItem(tr("Close applications, VPN and encrypted storage"), QStringLiteral("close"));
    form->addRow(tr("When leaving this workspace"), leave);
    auto *storageNote = new QLabel(tr("Keeping applications running also keeps encrypted files unlocked. "
        "The same password opens the workspace and its files; there is no separate recovery password."), dialog);
    storageNote->setWordWrap(true);
    form->addRow(storageNote);
    connect(encrypt, &QCheckBox::toggled, dialog, [=](bool enabled) {
        if (enabled) {
            protect->setChecked(true);
            mode->setCurrentIndex(1);
        }
        protect->setEnabled(!enabled);
        mode->setEnabled(!enabled);
    });
    auto passwordRow = [dialog, form](const QString &label) {
        auto *row = new QWidget(dialog);
        auto *layout = new QHBoxLayout(row);
        layout->setContentsMargins(0, 0, 0, 0);
        auto *password = new QLineEdit(row);
        password->setEchoMode(QLineEdit::Password);
        password->setMaxLength(256);
        auto *eye = new QToolButton(row);
        eye->setIcon(QIcon(Ui::icon(QStringLiteral("eye"), 18, Ui::Theme::current().text,
                                    dialog->devicePixelRatioF())));
        eye->setAccessibleName(tr("Hold to show password"));
        eye->setToolTip(eye->accessibleName());
        connect(eye, &QToolButton::pressed, password, [password] {
            password->setEchoMode(QLineEdit::Normal);
        });
        connect(eye, &QToolButton::released, password, [password] {
            password->setEchoMode(QLineEdit::Password);
        });
        layout->addWidget(password, 1);
        layout->addWidget(eye);
        form->addRow(label, row);
        return password;
    };
    auto *password = passwordRow(tr("Password"));
    auto *confirm = passwordRow(tr("Repeat password"));
    auto *status = new QLabel(dialog);
    status->setWordWrap(true);
    status->hide();
    layout->addWidget(status);
    auto *buttons = new QDialogButtonBox(QDialogButtonBox::Ok | QDialogButtonBox::Cancel, dialog);
    buttons->button(QDialogButtonBox::Ok)->setText(tr("Create"));
    layout->addWidget(buttons);
    const auto separate = [protect, mode] { return protect->isChecked() && mode->currentIndex() == 1; };
    const auto refresh = [=] {
        form->setRowVisible(mode, protect->isChecked());
        form->setRowVisible(password->parentWidget(), separate());
        form->setRowVisible(confirm->parentWidget(), separate());
        if (!separate()) {
            password->clear();
            confirm->clear();
        }
    };
    const auto setCreating = [fields, buttons](bool creating) {
        fields->setEnabled(!creating);
        buttons->setEnabled(!creating);
    };
    connect(protect, &QCheckBox::toggled, dialog, refresh);
    connect(mode, &QComboBox::currentIndexChanged, dialog, refresh);
    connect(buttons, &QDialogButtonBox::rejected, dialog, &QDialog::reject);
    connect(buttons, &QDialogButtonBox::accepted, dialog, [=] {
        const QString label = name->text().trimmed();
        QString error;
        if (label.isEmpty() || label.contains(QLatin1Char(':')) || label.contains(QLatin1Char(',')))
            error = tr("Enter a workspace name without colons or commas.");
        else if (!homeName->text().isEmpty()
                 && !QRegularExpression(QStringLiteral("\\A[a-z][a-z0-9_-]{0,30}\\z"))
                         .match(homeName->text()).hasMatch())
            error = tr("Use a lower-case letter followed by letters, digits, underscores or dashes for the folder name.");
        else if (separate() && (password->text().isEmpty() || password->text() != confirm->text()))
            error = tr("Enter the same non-empty password twice.");
        if (!error.isEmpty()) {
            status->setText(error);
            status->show();
            return;
        }
        const QString protection = protect->isChecked() ? mode->currentData().toString()
                                                        : QStringLiteral("none");
        auto *job = m_profiles->add(label, protection, separate() ? password->text().toUtf8() : QByteArray(),
                                    homeName->text(), encrypt->isChecked() ? QStringLiteral("fscrypt") : QStringLiteral("none"),
                                    leave->currentData().toString());
        password->clear();
        confirm->clear();
        setCreating(true);
        status->setText(tr("Creating workspace…"));
        status->show();
        connect(job, &ProfileCommand::finished, dialog, [=](ProfileCommand::Result result) {
            if (result == ProfileCommand::Success) {
                dialog->accept();
                return;
            }
            setCreating(false);
            status->setText(job->message());
            status->show();
            if (result == ProfileCommand::Retained || result == ProfileCommand::Uncertain) {
                fields->setEnabled(false);
                buttons->button(QDialogButtonBox::Ok)->setEnabled(false);
            }
        });
    });
    refresh();
    name->setFocus();
    dialog->open();
}

void Taskbar::toggleStart()
{
    QScreen *screen = windowHandle() ? windowHandle()->screen() : this->screen();
    toggleFlyout(m_startMenu, {m_start}, [this, screen] {
        return new StartMenu(m_apps, screen,
                             {[this](const QString &id) { return isAppPinned(id); },
                              [this](const QString &id, bool pinned) { setAppPinned(id, pinned); }});
    });
}

void Taskbar::toggleQuickSettings(bool network)
{
    if (auto *quick = qobject_cast<QuickSettings *>(m_quickSettings.data());
        quick && quick->isVisible() && quick->showsNetwork() != network) {
        quick->showNetwork(network);
        return;
    }
    QScreen *screen = windowHandle() ? windowHandle()->screen() : this->screen();
    toggleFlyout(m_quickSettings, {m_quick}, [this, screen, network] {
        auto *quick = new QuickSettings(m_network, m_notifications, m_nightLight, screen);
        quick->showNetwork(network);
        return quick;
    });
}

void Taskbar::toggleNotificationCenter()
{
    QScreen *screen = windowHandle() ? windowHandle()->screen() : this->screen();
    m_banner->hide();
    toggleFlyout(m_notificationCenter, {m_clock},
                 [this, screen] { return new NotificationCenter(m_notifications, screen); });
}

void Taskbar::layoutButtons()
{
    // Center: Start, desktops, then the apps; all separated by 4px.
    QList<QWidget *> center{m_start, m_desktops, m_innerDesktops};
    int centerWidth = m_start->width()
        + (!m_desktops->isHidden() ? Gap + m_desktops->width() : 0)
        + (!m_innerDesktops->isHidden() ? Gap + m_innerDesktops->width() : 0);
    for (const Slot &slot : std::as_const(m_slots)) {
        center.append(slot.button);
        centerWidth += Gap + slot.button->width();
    }
    int x = m_alignLeft ? SidePadding : (width() - centerWidth) / 2;
    for (QWidget *widget : std::as_const(center)) {
        if (widget->isHidden()) continue;
        // The dragged app follows the pointer; its place stays free.
        if (!(m_dragging && widget == m_pressed))
            widget->move(x, (height() - widget->height()) / 2);
        x += widget->width() + Gap;
    }

    // Right: chevron, language, quick settings, clock.
    int right = width() - SidePadding;
    for (QWidget *widget : {static_cast<QWidget *>(m_clock), static_cast<QWidget *>(m_quick),
                            static_cast<QWidget *>(m_language), static_cast<QWidget *>(m_chevron)}) {
        if (widget->isHidden())
            continue;
        right -= widget->width();
        widget->move(right, (height() - widget->height()) / 2);
        right -= Gap;
    }
    // The row may have moved under a stationary file drag.
    if (m_fileDrop)
        m_fileDrop->revalidate();
}

void Taskbar::resizeEvent(QResizeEvent *event)
{
    QWidget::resizeEvent(event);
    layoutButtons();
}

bool Taskbar::eventFilter(QObject *watched, QEvent *event)
{
    if (event->type() == QEvent::MouseButtonPress || event->type() == QEvent::MouseButtonRelease) {
        const bool start = watched == m_start;
        Slot *slot = slotForButton(watched);
        if (start || slot) {
            auto *mouse = static_cast<QMouseEvent *>(event);
            auto *button = static_cast<QAbstractButton *>(watched);
            qCDebug(taskbarInteraction) << (start ? "start-pointer" : "dock-pointer")
                                      << event->type() << mouse->button()
                                      << button->isDown() << m_dragging;
        }
    }
    if (watched == m_clock && event->type() == QEvent::Resize)
        layoutButtons();
    if (watched == m_trayFlyout && (event->type() == QEvent::Show || event->type() == QEvent::Hide))
        m_chevron->setHighlighted(event->type() == QEvent::Show);
    if ((event->type() == QEvent::MouseButtonPress || event->type() == QEvent::MouseMove
         || event->type() == QEvent::MouseButtonRelease)
        && dragApp(watched, static_cast<QMouseEvent *>(event))) {
        if (event->type() == QEvent::MouseButtonRelease)
            qCDebug(taskbarInteraction) << "dock-drag-release-consumed";
        return true;
    }
    if (event->type() == QEvent::MouseButtonRelease) {
        // Middle click on an app starts another instance.
        auto *mouse = static_cast<QMouseEvent *>(event);
        if (mouse->button() == Qt::MiddleButton) {
            if (Slot *slot = slotForButton(watched); slot && slot->entry) {
                slot->entry->launch();
                return true;
            }
        }
    }
    return QWidget::eventFilter(watched, event);
}

bool Taskbar::dragApp(QObject *watched, QMouseEvent *event)
{
    Slot *slot = slotForButton(watched);
    if (!slot)
        return false;
    DockButton *button = slot->button;
    const QPoint pos = mapFromGlobal(event->globalPosition().toPoint());
    switch (event->type()) {
    case QEvent::MouseButtonPress:
        if (event->button() == Qt::LeftButton) {
            m_pressed = button;
            m_pressPos = pos;
            m_grabX = pos.x() - button->x();
            m_dragging = false;
        }
        return false;
    case QEvent::MouseMove: {
        if (m_pressed != button || !(event->buttons() & Qt::LeftButton))
            return false;
        if (!m_dragging) {
            if (qAbs(pos.x() - m_pressPos.x()) < QApplication::startDragDistance())
                return false;
            m_dragging = true;
            qCDebug(taskbarInteraction) << "dock-drag-start";
            button->setDown(false);
            button->raise();
        }
        // Between the places of the first and the last app; app buttons are one size.
        const int first = !m_innerDesktops->isHidden() ? m_innerDesktops->x() + m_innerDesktops->width() + Gap
                                                     : (!m_desktops->isHidden() ? m_desktops->x() + m_desktops->width() + Gap : m_start->x() + m_start->width() + Gap);
        const int last = first + int(m_slots.size() - 1) * (button->width() + Gap);
        const int x = qBound(first, pos.x() - m_grabX, last);
        button->move(x, button->y());
        // The app takes the place of the one whose middle it has passed.
        const qsizetype from = std::distance(m_slots.cbegin(),
                                             std::find_if(m_slots.cbegin(), m_slots.cend(),
                                                          [button](const Slot &s) { return s.button == button; }));
        const int middle = x + button->width() / 2;
        qsizetype to = 0;
        for (qsizetype i = 0; i < m_slots.size(); ++i) {
            if (i == from)
                continue;
            const DockButton *other = m_slots.at(i).button;
            if (middle > other->x() + other->width() / 2)
                to = i < from ? i + 1 : i;
        }
        if (to != from) {
            m_slots.move(from, to);
            layoutButtons();
        }
        return true;
    }
    case QEvent::MouseButtonRelease:
        if (event->button() != Qt::LeftButton || m_pressed != button)
            return false;
        m_pressed = nullptr;
        if (!m_dragging)
            return false;
        m_dragging = false;
        button->setDown(false);
        layoutButtons();
        savePinned();
        return true;
    default:
        return false;
    }
}

void Taskbar::paintEvent(QPaintEvent *)
{
    const Ui::Theme &t = Ui::Theme::current();
    QPainter painter(this);
    // Replace, not blend: repaints of a translucent surface must not stack the glass.
    painter.setCompositionMode(QPainter::CompositionMode_Source);
    // Without transparency effects the glass is as it reads over the desktop.
    QColor fill = t.glass;
    if (m_opaque) {
        const qreal coverage = fill.alphaF() * 100;
        fill.setAlpha(255);
        fill = Ui::mix(fill, t.desk, coverage);
    }
    painter.fillRect(rect(), fill);
    painter.setCompositionMode(QPainter::CompositionMode_SourceOver);
    painter.fillRect(QRect(0, 0, width(), 1), t.edge);
}
