// SPDX-License-Identifier: GPL-3.0-or-later
#include "config.h"
#include <QDir>
#include <QFile>
#include <QMap>
#include <QProcess>
#include <QTemporaryDir>
#include <QtTest>
#include <memory>

class SettingsConfigTest : public QObject {
    Q_OBJECT
    std::unique_ptr<QTemporaryDir> m_root;
    QString path(const QString &name) const { return m_root->filePath(name); }
    static void put(const QString &name, const QByteArray &data) {
        QVERIFY(QDir().mkpath(QFileInfo(name).absolutePath()));
        QFile file(name); QVERIFY(file.open(QIODevice::WriteOnly));
        QCOMPARE(file.write(data), data.size());
    }
    static QByteArray read(const QString &name) {
        QFile file(name); if (!file.open(QIODevice::ReadOnly)) return {};
        return file.readAll();
    }
private Q_SLOTS:
    void init() {
        m_root = std::make_unique<QTemporaryDir>(); QVERIFY(m_root->isValid());
        qputenv("XDG_CONFIG_HOME", m_root->path().toUtf8());
    }
    void legacyMigrationPreservesUnknownValues() {
        const auto legacy = path("openkaryon/session.env");
        const QByteArray original("# custom comment\nLANG=\"en_US.UTF-8\"\nCUSTOM='keep me'\nXKB_DEFAULT_LAYOUT=us\n");
        put(legacy, original);
        QCOMPARE(Config::sessionValue("LANG"), QString("en_US.UTF-8"));
        QString error;
        QVERIFY2(Config::setSessionValue("XKB_DEFAULT_LAYOUT", "us,ru", &error), qPrintable(error));
        QCOMPARE(read(legacy), original);
        QVERIFY(read(path("karyo/session.env")).contains("CUSTOM='keep me'"));
        QVERIFY(read(path("karyo/session.env")).contains("# custom comment"));
        QCOMPARE(Config::sessionValue("XKB_DEFAULT_LAYOUT"), QString("us,ru"));
        put(legacy, "LANG=old\n");
        QCOMPARE(Config::sessionValue("LANG"), QString("en_US.UTF-8"));
    }
    void existingPublicProfileAndDuplicateAssignments() {
        put(path("openkaryon/session.env"), "LANG=legacy\n");
        put(path("karyo/session.env"), "# preserve\nLANG=first\nexport LANG=\"last\"\nXKB_DEFAULT_OPTIONS=grp:alt_shift_toggle\n");
        QCOMPARE(Config::sessionValue("LANG"), QString("last"));
        QVERIFY(Config::setSessionValue("LANG", "ru_RU.UTF-8"));
        QCOMPARE(Config::sessionValue("LANG"), QString("ru_RU.UTF-8"));
        const auto profile = read(path("karyo/session.env"));
        QCOMPARE(profile.count("LANG="), 1);
        QVERIFY(profile.contains("XKB_DEFAULT_OPTIONS=grp:alt_shift_toggle"));
        QVERIFY(Config::setSessionValue("LANG", {}));
        QVERIFY(!read(path("karyo/session.env")).contains("LANG="));
        QVERIFY(Config::sessionValue("LANG").isEmpty());
    }
    void valuesRemainLiteralWhenTheSessionSourcesThem() {
        const QString marker = path("must-not-exist");
        const QString value = QString("$(touch %1) 'single' \"double\" $HOME \\literal").arg(marker);
        QVERIFY(Config::setSessionValue("KARYO_TEST_VALUE", value));
        QCOMPARE(Config::sessionValue("KARYO_TEST_VALUE"), value);
        QProcess shell;
        shell.start("/bin/sh", {"-c", ". \"$1\"; printf '%s' \"$KARYO_TEST_VALUE\"", "fixture", path("karyo/session.env")});
        QVERIFY(shell.waitForFinished()); QCOMPARE(shell.exitCode(), 0);
        QCOMPARE(QString::fromUtf8(shell.readAllStandardOutput()), value);
        QVERIFY(!QFileInfo::exists(marker));
    }
    void invalidAndFailedWritesPreserveData() {
        const auto profile = path("karyo/session.env"); put(profile, "LANG=keep\n");
        const QByteArray original = read(profile); QString error;
        QVERIFY(!Config::setSessionValue("INVALID;key", "value", &error)); QVERIFY(!error.isEmpty());
        QVERIFY(!Config::setSessionValue("LANG", "new\ninjected", &error));
        QVERIFY(!Config::setSessionValue("LANG\n", "value", &error));
        QCOMPARE(read(profile), original);
        QVERIFY(QFile::remove(profile)); QVERIFY(QDir().mkdir(profile));
        QVERIFY(!Config::setSessionValue("LANG", "new", &error)); QVERIFY(!error.isEmpty());
        QVERIFY(QFileInfo(profile).isDir());
    }
    void batchMigratesLegacyAndRepeatsIdentically() {
        const auto legacy = path("openkaryon/session.env"), profile = path("karyo/session.env");
        const QByteArray original("# custom comment\nXKB_DEFAULT_LAYOUT=us\nCUSTOM='  keep me  '\nXKB_DEFAULT_OPTIONS=compose:ralt\n");
        put(legacy, original);
        const QMap<QString, QString> values{{"XKB_DEFAULT_LAYOUT", "us,ru"}, {"XKB_DEFAULT_OPTIONS", "grp:caps_toggle"}};
        const QByteArray expected("# custom comment\nCUSTOM='  keep me  '\n"
                                  "XKB_DEFAULT_LAYOUT='us,ru'\nXKB_DEFAULT_OPTIONS='grp:caps_toggle'\n");
        QString error;
        for (int i = 0; i < 2; ++i) {
            QVERIFY2(Config::setSessionValues(values, &error), qPrintable(error));
            QCOMPARE(read(profile), expected);
        }
        QCOMPARE(read(legacy), original);
        QCOMPARE(Config::sessionValue("CUSTOM"), QString("  keep me  "));
    }
    void batchDistinguishesRemovalFromExplicitEmpty() {
        const auto profile = path("karyo/session.env");
        put(profile, "LANG=old\nXKB_DEFAULT_OPTIONS=compose:ralt\n");
        QVERIFY(Config::setSessionValues({{"LANG", QString()}, {"XKB_DEFAULT_OPTIONS", QString("")}}, nullptr));
        QCOMPARE(read(profile), QByteArray("XKB_DEFAULT_OPTIONS=''\n"));
        QVERIFY(Config::sessionValue("LANG").isNull());
        const QString empty = Config::sessionValue("XKB_DEFAULT_OPTIONS");
        QVERIFY(empty.isEmpty() && !empty.isNull());
        // The single-value call keeps treating any empty value as removal.
        QVERIFY(Config::setSessionValue("XKB_DEFAULT_OPTIONS", QString("")));
        QVERIFY(Config::sessionValue("XKB_DEFAULT_OPTIONS").isNull());
    }
    void explicitEmptyAssignmentsReadAsNonNull() {
        put(path("karyo/session.env"), "A=\nB=\"\"\nC= # comment\nD='' # comment\nE=old\nE=\nF=#literal\n");
        for (const QString key : {"A", "B", "C", "D", "E"}) {
            const QString value = Config::sessionValue(key);
            QVERIFY2(value.isEmpty() && !value.isNull(), qPrintable(key));
        }
        QCOMPARE(Config::sessionValue("F"), QString("#literal"));
        QVERIFY(Config::sessionValue("ABSENT").isNull());
    }
    void failedBatchChangesNothing() {
        const auto legacy = path("openkaryon/session.env");
        const QByteArray original("XKB_DEFAULT_LAYOUT=us\nXKB_DEFAULT_OPTIONS=compose:ralt\n");
        put(legacy, original); QString error;
        QVERIFY(!Config::setSessionValues({{"XKB_DEFAULT_LAYOUT", "ru"}, {"XKB_DEFAULT_OPTIONS", "new\ninjected"}}, &error));
        QVERIFY(!error.isEmpty());
        QVERIFY(!Config::setSessionValues({{"XKB_DEFAULT_LAYOUT", "ru"}, {"invalid key", "value"}}, &error));
        QVERIFY(!QFileInfo::exists(path("karyo")));
        put(path("karyo"), "not a directory"); // The save itself now fails.
        QVERIFY(!Config::setSessionValues({{"XKB_DEFAULT_LAYOUT", "ru"}, {"XKB_DEFAULT_OPTIONS", "grp:caps_toggle"}}, &error));
        QVERIFY(!error.isEmpty());
        QCOMPARE(read(legacy), original);
        QCOMPARE(Config::sessionValue("XKB_DEFAULT_LAYOUT"), QString("us"));
        QCOMPARE(Config::sessionValue("XKB_DEFAULT_OPTIONS"), QString("compose:ralt"));
    }
    void unrelatedBytesSurviveWrites() {
        const auto profile = path("karyo/session.env");
        const QByteArray unrelated("# caf\xe9 in Latin-1\n\n  # indented\nCUSTOM='  \xd0\xbf\xd1\x80  '  # note\n");
        put(profile, unrelated + "LANG=old\n");
        QVERIFY(Config::setSessionValue("LANG", "ru_RU.UTF-8"));
        QCOMPARE(read(profile), unrelated + "LANG='ru_RU.UTF-8'\n");
        QCOMPARE(Config::sessionValue("CUSTOM"), QString::fromUtf8("  \xd0\xbf\xd1\x80  "));
    }
    void lookAndShellSettingsKeepCompatiblePaths() {
        QVERIFY(Config::desktop().fileName().endsWith("/openkaryon/desktop.conf"));
        QVERIFY(Config::shell().fileName().endsWith("/openkaryon/shell.conf"));
        QCOMPARE(Config::initials(QString::fromUtf8("Тестовый Пользователь")), QString::fromUtf8("ТП"));
        QCOMPARE(Config::initials("  One   Two Three  "), QString("OT"));
        QVERIFY(!Config::userLogin().isEmpty());
    }
};
QTEST_GUILESS_MAIN(SettingsConfigTest)
#include "configtest.moc"
