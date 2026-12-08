// SPDX-License-Identifier: GPL-3.0-or-later
// Explicit native QA helper; never installed or run by ordinary ctest.
#include "pamcheck.h"
#include <QCoreApplication>
#include <QTimer>
#include <cstdio>
#include <pwd.h>
#include <unistd.h>

int main(int argc, char **argv)
{
    QCoreApplication app(argc, argv);
    const passwd *account = getpwuid(getuid());
    const bool repeat = argc == 2 && QByteArray(argv[1]) == "--repeat";
    if ((argc != 1 && !repeat) || getuid() < 1000 || getuid() != geteuid() || !account)
        return 2;
    QByteArray input;
    for (int c; (c = std::getchar()) != EOF && c != '\n';) {
        if (input.size() >= 1024 || c == 0 || c == '\r')
            return 2;
        input.append(char(c));
    }
    if (input.isEmpty())
        return 2;
    PamCheck check(QStringLiteral("karyo-lock"));
    int remaining = repeat ? 2 : 1;
    QObject::connect(&check, &PamCheck::finished, &app, [&](bool ok) {
        if (ok && --remaining > 0) {
            // The first authentication leaves the home open. The next one must
            // still authenticate and accept that retained kernel key.
            QTimer::singleShot(0, &check, [&] {
                check.check(QString::fromLocal8Bit(account->pw_name), QString::fromUtf8(input));
            });
            return;
        }
        input.fill('\0');
        std::puts(ok ? (repeat ? "ENCRYPTED_HOME_PAM_UNLOCKED_TWICE" : "ENCRYPTED_HOME_PAM_UNLOCKED")
                     : "ENCRYPTED_HOME_PAM_FAILED");
        QCoreApplication::exit(ok ? 0 : 1);
    });
    QTimer::singleShot(45000, &app, [] { QCoreApplication::exit(3); });
    check.check(QString::fromLocal8Bit(account->pw_name), QString::fromUtf8(input));
    if (!repeat) input.fill('\0');
    return app.exec();
}
