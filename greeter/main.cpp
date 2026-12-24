// SPDX-License-Identifier: GPL-3.0-or-later
#include "greetd.h"
#include "appearance.h"
#ifdef KARYO_LIGHTDM
#include "lightdmtransport.h"
#include <QScreen>
#endif
#include "greeterwindow.h"
#include <QApplication>
#include <QLibraryInfo>
#include <QLocale>
#include <QTimer>
#include <QTranslator>
#include <cstdio>
#include <karyo/ui/password.h>
#include <karyo/ui/style.h>
#include <karyo/ui/theme.h>

int main(int argc, char **argv)
{
    if (argc != 1)
    {
        const bool help = argc == 2 && qstrcmp(argv[1], "--help") == 0;
#ifdef KARYO_LIGHTDM
        std::fputs("Usage: karyo-lightdm-greeter\n", help ? stdout : stderr);
#else
        std::fputs("Usage: karyo-greeter\nRun as a greetd greeter under a Wayland kiosk compositor.\n",
            help ? stdout : stderr);
#endif
        return help ? 0 : 2;
    }
#ifdef KARYO_LIGHTDM
    qputenv("QT_QPA_PLATFORM", "xcb");
#else
    qputenv("QT_QPA_PLATFORM", "wayland");
#endif
    QApplication app(argc, argv);
    QApplication::setApplicationName(QStringLiteral("karyo-greeter"));
    QApplication::setOrganizationName(QStringLiteral("karyo"));
    QApplication::setDesktopFileName(QStringLiteral("karyo-greeter"));
    QTranslator qtTranslator, translator;
    if (qtTranslator.load(QLocale(), QStringLiteral("qtbase"), QStringLiteral("_"),
            QLibraryInfo::path(QLibraryInfo::TranslationsPath)))
        QApplication::installTranslator(&qtTranslator);
    if (translator.load(
            QLocale(), QStringLiteral("karyo-greeter"), QStringLiteral("_"), QStringLiteral(":/i18n")))
        QApplication::installTranslator(&translator);
#ifdef KARYO_LIGHTDM
    LightdmTransport transport;
#else
    Greetd transport;
#endif
    if (!transport.connectToDaemon())
    {
        std::fputs("karyo-greeter: cannot connect to the display manager\n", stderr);
        return 1;
    }
    const auto accounts = Karyo::Accounts::DesktopAccounts::load();
    QString inventoryError;
    const auto users = systemGreeterUsers(accounts, &inventoryError);
    auto sessions = greeterSessions();
#ifdef KARYO_LIGHTDM
    // LightDM selects an installed session by ID. Never pass Exec or a user command.
    for (auto &session : sessions)
        session.command = {session.id};
#endif
    auto selected = readGreeterSelection();
#ifdef KARYO_LIGHTDM
    if (transport.hideUsers())
        selected.user.clear();
#endif
    selected.user = accounts.ownerOf(selected.user);
    int userIndex = 0;
    for (int i = 0; i < users.size(); ++i)
        if (users.at(i).login == selected.user)
            userIndex = i;
    const auto appearance = users.isEmpty()
        ? GreeterAppearance()
        : readGreeterAppearance(users.at(userIndex).login, users.at(userIndex).uid);
    if (!applyGreeterAppearance(appearance))
        std::fputs("karyo-greeter: could not save appearance preferences\n", stderr);
    Karyo::Ui::Theme::followConfiguration();
    Karyo::Ui::applyStyle();
    if (!inventoryError.isEmpty())
        selected.error = inventoryError;
    GreeterWindow window(&transport, users, sessions, selected);
#ifdef KARYO_LIGHTDM
    if (transport.hideUsers())
        window.requestLogin();
#endif
    QObject::connect(&window, &GreeterWindow::accepted, &app, &QCoreApplication::quit);
    QObject::connect(&window, &GreeterWindow::preferenceError, &app,
        [](const QString &text) { std::fprintf(stderr, "karyo-greeter: %s\n", qPrintable(text)); });
    QObject::connect(&window, &GreeterWindow::connectionFailed, &app,
        [&app](const QString &text)
        {
            Q_UNUSED(text);
            std::fputs("karyo-greeter: display manager connection lost\n", stderr);
            QTimer::singleShot(1000, &app, [&app] { app.exit(1); });
        });
#ifdef KARYO_LIGHTDM
    // Xgreeters run without a window manager. Fill the primary output and
    // decorate the rest without duplicating password fields.
    auto *primary = app.primaryScreen();
    if (!primary)
        return 1;
    auto place = [](SignInView *view, QScreen *screen) {
        view->setWindowFlags(Qt::FramelessWindowHint | Qt::X11BypassWindowManagerHint);
        view->setGeometry(screen->geometry());
        QObject::connect(screen, &QScreen::geometryChanged, view,
            [view](const QRect &rect) { view->setGeometry(rect); });
        view->show();
    };
    for (auto *screen : app.screens()) {
        if (screen == primary)
            continue;
        auto *background = new SignInView(true);
        background->setAttribute(Qt::WA_DeleteOnClose);
        QObject::connect(screen, &QObject::destroyed, background, &QWidget::close);
        place(background, screen);
    }
    place(&window, primary);
    window.activateWindow();
#else
    // The kiosk compositor controls the output size. An initial fullscreen
    // request can reach cage before its xdg_surface has been initialized.
    window.show();
#endif
    window.password()->setFocus();
    return QApplication::exec();
}
