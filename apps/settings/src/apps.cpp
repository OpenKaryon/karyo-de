// SPDX-License-Identifier: GPL-3.0-or-later
// Apps (default apps through mimeapps.list, installed apps) and Accounts.
#include "config.h"
#include "pages.h"
#include "profilecontrol.h"
#include "userdialog.h"
#include "vpnloss.h"
#include <QJsonObject>
#include "widgets.h"

#include <karyo/ui/desktopentry.h>
#include "desktopaccounts.h"
#include "desktopsettings.h"
#include "defaultapps.h"
#include <QMessageBox>
#include <QSignalBlocker>

#include <QComboBox>
#include <QDir>
#include <QFile>
#include <QLineEdit>
#include <QPushButton>
#include <QSaveFile>
#include <QStandardPaths>
#include <QTextStream>
#include <QVBoxLayout>

#include <algorithm>

#include <pwd.h>
#include <unistd.h>

namespace {

class AppsPage : public SettingsPage
{
    Q_OBJECT
public:
    explicit AppsPage(QWidget *parent)
        : SettingsPage(tr("Apps"), parent)
    {
        addKeywords({tr("Default apps"), tr("Web browser"), tr("Installed apps"), QStringLiteral("browser")});
        column()->addWidget(sectionHeading(tr("Default apps")));
        struct Kind
        {
            QString glyph;
            QString name;
            QStringList mimeTypes;
        };
        const QList<Kind> kinds = {
            {QStringLiteral("globe"), tr("Web browser"),
             {QStringLiteral("x-scheme-handler/http"), QStringLiteral("x-scheme-handler/https"), QStringLiteral("text/html")}},
            {QStringLiteral("folder"), tr("Files"), {QStringLiteral("inode/directory")}},
            {QStringLiteral("file-pen-line"), tr("Text editor"), {QStringLiteral("text/plain")}},
            {QStringLiteral("image"), tr("Image viewer"),
             {QStringLiteral("image/png"), QStringLiteral("image/jpeg"), QStringLiteral("image/gif"),
              QStringLiteral("image/webp"), QStringLiteral("image/svg+xml")}},
            {QStringLiteral("file-text"), tr("PDF documents"), {QStringLiteral("application/pdf")}},
            {QStringLiteral("mail"), tr("Email"), {QStringLiteral("x-scheme-handler/mailto")}},
        };
        for (const Kind &kind : kinds) {
            const QList<DesktopEntry> candidates = DesktopEntry::forMimeType(kind.mimeTypes.first());
            auto *row = new SettingRow(kind.glyph, kind.name, QString(), this);
            if (candidates.isEmpty()) {
                row->setValue(tr("No app installed"));
                column()->addWidget(row);
                continue;
            }
            auto *combo = settingCombo();
            const auto current = DesktopEntry::defaultFor(kind.mimeTypes.first());
            for (const DesktopEntry &entry : candidates) {
                combo->addItem(entry.name, entry.id);
                if (current && current->id == entry.id)
                    combo->setCurrentIndex(combo->count() - 1);
            }
            const QStringList types = kind.mimeTypes;
            connect(combo, &QComboBox::activated, this,
                    [combo, types, previous = combo->currentIndex()](int index) mutable {
                        const QString id = combo->itemData(index).toString();
                        // Candidates only need to support the first type of the group.
                        QStringList supported;
                        for (const QString &type : types) {
                            const QList<DesktopEntry> apps = DesktopEntry::forMimeType(type);
                            if (type == types.first()
                                || std::any_of(apps.cbegin(), apps.cend(),
                                               [&id](const DesktopEntry &app) { return app.id == id; }))
                                supported.append(type);
                        }
                        QString error;
                        if (DefaultApps::set(supported, id, &error)) {
                            previous = index;
                            return;
                        }
                        const QSignalBlocker blocker(combo);
                        combo->setCurrentIndex(previous);
                        auto *message = new QMessageBox(QMessageBox::Warning, tr("Could not change the default app"),
                            error, QMessageBox::Ok, combo);
                        message->setTextFormat(Qt::PlainText);
                        message->setAttribute(Qt::WA_DeleteOnClose);
                        message->open();
                    });
            row->setControl(combo);
            column()->addWidget(row);
        }

        column()->addWidget(sectionHeading(tr("Installed apps")));
        auto *filter = new QLineEdit(this);
        filter->setPlaceholderText(tr("Search apps"));
        filter->setClearButtonEnabled(true);
        column()->addWidget(filter);
        m_list = new QVBoxLayout;
        m_list->setSpacing(10);
        column()->addLayout(m_list);
        connect(filter, &QLineEdit::textChanged, this, &AppsPage::showApps);
        showApps(QString());
    }

private:
    void showApps(const QString &filter)
    {
        while (QLayoutItem *item = m_list->takeAt(0)) {
            delete item->widget();
            delete item;
        }
        QList<DesktopEntry> entries = DesktopEntry::all();
        std::sort(entries.begin(), entries.end(), [](const DesktopEntry &a, const DesktopEntry &b) {
            return QString::localeAwareCompare(a.name, b.name) < 0;
        });
        for (const DesktopEntry &entry : std::as_const(entries)) {
            if (entry.noDisplay || entry.exec.isEmpty())
                continue;
            if (!filter.isEmpty() && !entry.name.contains(filter, Qt::CaseInsensitive))
                continue;
            auto *row = new SettingRow(entry.terminal ? QStringLiteral("square-terminal") : QStringLiteral("app-window"),
                                       entry.name, entry.comment.isEmpty() ? entry.genericName : entry.comment, this);
            auto *open = new QPushButton(tr("Open"));
            connect(open, &QPushButton::clicked, this, [entry] { entry.launch(); });
            row->setControl(open);
            m_list->addWidget(row);
        }
    }

    QVBoxLayout *m_list;
};

class AccountsPage : public SettingsPage
{
    Q_OBJECT
public:
    explicit AccountsPage(QWidget *parent)
        : SettingsPage(tr("Accounts"), parent)
    {
        addKeywords({tr("Password"), tr("Your info"), tr("Other users"), tr("Workspaces")});
        column()->addWidget(sectionHeading(tr("Your info")));
        auto *info = new FactsCard(this);
        const passwd *pw = getpwuid(getuid());
        const auto accounts = Karyo::Accounts::DesktopAccounts::load();
        const auto protection = Karyo::Accounts::DesktopSettings::load(
            pw ? QString::fromLocal8Bit(pw->pw_name) : QString());
        if (!accounts.valid() || !protection.valid())
            column()->addWidget(note(tr("Workspace account configuration is unavailable."), this));
        const QString owner = accounts.ownerOf(Config::userLogin());
        const bool child = owner != Config::userLogin();
        info->setFacts({{tr("Name"), Config::userName()},
                        {tr("User name"), Config::userLogin()},
                        {tr("Account type"), Config::isAdministrator() ? tr("Administrator") : tr("Standard user")},
                        {tr("Home folder"), QDir::homePath()},
                        {tr("Shell"), pw ? QString::fromLocal8Bit(pw->pw_shell) : QString()}});
        column()->addWidget(info);

        const QString passwordMode = protection.passwordMode();
        const QString passwordDetail = child && protection.valid() && passwordMode != QLatin1String("separate")
            ? tr("Shared with the main account %1").arg(owner)
            : tr("Change it in a terminal; you type the current one first");
        auto *password = new SettingRow(QStringLiteral("key-round"), tr("Password"), passwordDetail, this);
        auto *change = new QPushButton(tr("Change"));
        connect(change, &QPushButton::clicked, this, [] { runInTerminal(QStringLiteral("passwd")); });
        password->setControl(change);
        column()->addWidget(password);

        // Karyo desktops (openkaryon-desktops): this desktop locks when it is
        // left, so coming back asks for the password. Off, switching is instant.
        column()->addWidget(sectionHeading(tr("Workspaces")));
        const bool protectedDesktop = protection.protectedEntry();
        auto *lock = new SettingRow(QStringLiteral("lock"), tr("Ask for the password when switching here"),
                                    !protection.valid() ? tr("Workspace account configuration is unavailable.")
                                    : protectedDesktop ? tr("Password protection was enabled for this workspace")
                                                     : tr("Ctrl+Alt+Left/Right and the taskbar switch workspaces"), this);
        auto *toggle = lock->addToggle(protectedDesktop
                                      || Config::shell().value(QStringLiteral("Desktops/lockOnLeave"), false).toBool());
        toggle->setEnabled(protection.valid() && !protectedDesktop);
        connect(toggle, &QAbstractButton::toggled, this,
                [](bool on) { Config::shell().setValue(QStringLiteral("Desktops/lockOnLeave"), on); });
        column()->addWidget(lock);

        auto *control = new ProfileControl(this);
        auto *leave = new SettingRow(QStringLiteral("log-out"), tr("When leaving this workspace"),
            tr("Keeping applications running also keeps encrypted files unlocked."), this);
        auto *leaveMode = new QComboBox(this);
        leaveMode->addItem(tr("Keep applications and VPN running"), QStringLiteral("keep"));
        leaveMode->addItem(tr("Close applications, VPN and encrypted storage"), QStringLiteral("close"));
        const int initialLeave = protection.onLeave() == QLatin1String("close") ? 1 : 0;
        leaveMode->setCurrentIndex(initialLeave);
        leaveMode->setEnabled(child && protection.valid() && control->available());
        const QString workspaceLogin = pw ? QString::fromLocal8Bit(pw->pw_name) : QString();
        connect(leaveMode, &QComboBox::activated, this, [=](int index) {
            leaveMode->setEnabled(false);
            auto *job = control->options(workspaceLogin, leaveMode->itemData(index).toString());
            connect(job, &ProfileCommand::finished, this, [=](ProfileCommand::Result result) {
                if (result != ProfileCommand::Success) {
                    const auto current = Karyo::Accounts::DesktopSettings::load(workspaceLogin);
                    leaveMode->setCurrentIndex(current.onLeave() == QLatin1String("close") ? 1 : 0);
                    QMessageBox::warning(this, tr("Workspace options"), job->message());
                }
                leaveMode->setEnabled(true);
            });
        });
        leave->setControl(leaveMode);
        column()->addWidget(leave);
        if (accounts.valid() && child && protection.valid() && protection.vpn() == QLatin1String("chain")) {
            addKeywords({tr("VPN"), tr("Outer VPN failure")});
            if (auto *row = createVpnLossRow(this, control, workspaceLogin, [workspaceLogin] {
                    return Karyo::Accounts::DesktopSettings::load(workspaceLogin);
                })) {
                column()->addWidget(row);
                column()->addWidget(note(tr("Sign out of this workspace and back in to apply. Switching workspaces is not enough. "
                    "Direct reconnection exposes your network address to VPN peers. Apps still require an approved exit.")));
            }
        }
        if (protection.homeEncryption() == QLatin1String("fscrypt"))
            column()->addWidget(note(tr("The workspace password also unlocks its encrypted home. "
                "Change it using passwd; no separate recovery password is configured."), this));

        column()->addWidget(sectionHeading(tr("Other users")));
        auto *addUser = new QPushButton(tr("Add user…"), this);
        addUser->setObjectName(QStringLiteral("addIndependentUser"));
        addUser->setEnabled(control->available());
        connect(addUser, &QPushButton::clicked, this, [this, control] { showNewUserDialog(this, control); });
        column()->addWidget(addUser);
        bool any = false;
        setpwent();
        while (const passwd *other = getpwent()) {
            const QString shell = QString::fromLocal8Bit(other->pw_shell);
            if (other->pw_uid < 1000 || other->pw_uid >= 60000 || other->pw_uid == getuid()
                || shell.endsWith(QLatin1String("nologin")) || shell.endsWith(QLatin1String("false"))
                || accounts.isChild(QString::fromLocal8Bit(other->pw_name))
                || QString::fromLocal8Bit(other->pw_name) == owner)
                continue;
            const QString name = QString::fromLocal8Bit(other->pw_gecos).section(QLatin1Char(','), 0, 0);
            column()->addWidget(new SettingRow(QStringLiteral("circle-user-round"),
                                               name.isEmpty() ? QString::fromLocal8Bit(other->pw_name) : name,
                                               QString::fromLocal8Bit(other->pw_name), this));
            any = true;
        }
        endpwent();
        if (!any)
            column()->addWidget(note(tr("You are the only user on this computer.")));
    }
};

} // namespace

SettingsPage *createAppsPage(QWidget *parent) { return new AppsPage(parent); }
SettingsPage *createAccountsPage(QWidget *parent) { return new AccountsPage(parent); }

QWidget *createVpnLossRow(QWidget *parent, ProfileControl *control, const QString &login,
    std::function<Karyo::Accounts::DesktopSettings()> readSettings)
{
    const auto initial = readSettings();
    if (!initial.valid() || initial.nextOuterLoss().isEmpty())
        return nullptr;
    auto *row = new SettingRow(QStringLiteral("shield"), AccountsPage::tr("Outer VPN failure"), {}, parent);
    auto *mode = new QComboBox(row);
    mode->setAccessibleName(AccountsPage::tr("After next sign-in"));
    mode->addItem(AccountsPage::tr("Block the network"), QStringLiteral("block"));
    mode->addItem(AccountsPage::tr("Reconnect inner VPN directly"), QStringLiteral("direct-inner-only"));
    row->setControl(mode);
    auto refresh = [=](const auto &current) {
        const int index = mode->findData(current.nextOuterLoss());
        const bool valid = current.valid() && index >= 0;
        mode->setCurrentIndex(valid ? index : -1);
        mode->setEnabled(valid && control->available());
        row->setDescription(!valid ? AccountsPage::tr("Workspace account configuration is unavailable.")
            : current.vpnOuterLoss() == QLatin1String("block")
                ? AccountsPage::tr("Current session: block the network")
                : AccountsPage::tr("Current session: reconnect only the inner VPN directly"));
    };
    refresh(initial);
    QObject::connect(mode, &QComboBox::activated, row, [=](int index) {
        const auto choice = mode->itemData(index).toString();
        const auto before = readSettings();
        if (!before.valid() || before.nextOuterLoss().isEmpty() || choice == before.nextOuterLoss()) {
            refresh(before);
            return;
        }
        mode->setEnabled(false);
        auto *job = control->chainLoss(choice);
        QObject::connect(job, &ProfileCommand::finished, row, [=](ProfileCommand::Result result) {
            const auto current = readSettings();
            refresh(current);
            const auto reply = job->response().object();
            if (result != ProfileCommand::Success || !current.valid() || current.nextOuterLoss() != choice
                || reply.value(QStringLiteral("user")).toString() != login
                || reply.value(QStringLiteral("current")).toString() != current.vpnOuterLoss())
                QMessageBox::warning(row, AccountsPage::tr("Outer VPN failure"),
                    AccountsPage::tr("Could not confirm the change. Check the selection and try again."));
        });
    });
    return row;
}

#include "apps.moc"
