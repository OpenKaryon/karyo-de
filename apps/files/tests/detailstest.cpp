// SPDX-License-Identifier: GPL-3.0-or-later
#include "detailspane.h"
#include <QCryptographicHash>
#include <QFile>
#include <QLabel>
#include <QDir>
#include <QTemporaryDir>
#include <QtTest>

#include <sys/stat.h>

class DetailsTest : public QObject {
    Q_OBJECT
    static QString value(DetailsPane &pane, const QString &key) {
        for (auto *label : pane.findChildren<QLabel *>()) {
            if (label->text() != key)
                continue;
            const auto siblings = label->parentWidget()->findChildren<QLabel *>(QString(), Qt::FindDirectChildrenOnly);
            for (auto *sibling : siblings)
                if (sibling != label)
                    return sibling->text();
        }
        return {};
    }
    static void put(const QString &path, int bytes) {
        QFile file(path); QVERIFY(file.open(QIODevice::WriteOnly));
        QCOMPARE(file.write(QByteArray(bytes, 'x')), bytes);
    }
private Q_SLOTS:
    void hierarchicalCacheRefreshAndSymlinks() {
        QTemporaryDir root;
        const QString folder = root.filePath("project"), child = folder + "/nested";
        QVERIFY(QDir().mkpath(child));
        put(folder + "/root.txt", 12); put(child + "/child.txt", 40);
        QVERIFY(QFile::link(folder, child + "/loop"));
        DetailsPane pane; pane.show();
        pane.showInfos({QFileInfo(folder)}, root.path());
        QTRY_COMPARE(value(pane, "Contains"), QString("Files: 2 · Folders: 1"));
        QCOMPARE(value(pane, "Size"), QString("52 B"));
        // A completed ancestor scan caches each child, avoiding a second tree walk.
        put(child + "/later.txt", 100);
        pane.showInfos({QFileInfo(child)}, folder);
        QCOMPARE(value(pane, "Contains"), QString("Files: 1 · Folders: 0"));
        QCOMPARE(value(pane, "Size"), QString("40 B"));
        pane.clearFolderSizes(); pane.showInfos({QFileInfo(child)}, folder);
        QTRY_COMPARE(value(pane, "Contains"), QString("Files: 2 · Folders: 0"));
        QCOMPARE(value(pane, "Size"), QString("140 B"));
    }
    void selectedItemCountMatchesOpenFolder() {
        QTemporaryDir root;
        const QString folder = root.filePath("folder");
        QVERIFY(QDir().mkpath(folder + "/nested"));
        put(folder + "/file", 5); put(folder + "/.hidden", 7);
        QVERIFY(QFile::link(folder + "/file", folder + "/link"));
        QVERIFY(QFile::link(folder + "/missing", folder + "/broken"));
        QCOMPARE(::mkfifo(QFile::encodeName(folder + "/pipe").constData(), 0600), 0);
        DetailsPane pane; pane.show();
        const auto itemCount = [&pane] {
            for (const auto *label : pane.findChildren<QLabel *>())
                if (label->text().startsWith("Folder · "))
                    return label->text();
            return QString();
        };
        // Open folder: file, link and nested; the rest is hidden or system.
        pane.showInfos({}, folder);
        QCOMPARE(itemCount(), QString("Folder · 3 items"));
        pane.showInfos({QFileInfo(folder)}, root.path());
        QTRY_COMPARE(value(pane, "Size"), QString("12 B"));
        QCOMPARE(itemCount(), QString("Folder · 3 items"));
        QCOMPARE(value(pane, "Contains"), QString("Files: 2 · Folders: 1"));
    }
    void replacedFolderInvalidatesCache() {
        QTemporaryDir root;
        const QString folder = root.filePath("folder"), moved = root.filePath("moved"), next = root.filePath("next");
        QVERIFY(QDir().mkpath(folder)); QVERIFY(QDir().mkpath(next));
        put(folder + "/old", 12); put(next + "/new", 30);
        DetailsPane pane; pane.show();
        pane.showInfos({QFileInfo(folder)}, root.path());
        QTRY_COMPARE(value(pane, "Size"), QString("12 B"));
        QVERIFY(QDir().rename(folder, moved)); QVERIFY(QDir().rename(next, folder));
        pane.showInfos({QFileInfo(folder)}, root.path());
        QCOMPARE(value(pane, "Size"), QString("Calculating…"));
        QTRY_COMPARE(value(pane, "Size"), QString("30 B"));
        pane.showInfos({QFileInfo(moved)}, root.path());
        QTRY_COMPARE(value(pane, "Size"), QString("12 B"));
    }
    void replacementDuringCalculation_data() {
        QTest::addColumn<bool>("folder");
        QTest::newRow("folder size") << true;
        QTest::newRow("checksum") << false;
    }
    void replacementDuringCalculation() {
        QFETCH(bool, folder);
        QTemporaryDir root;
        const QString path = root.filePath("item"), next = root.filePath("next");
        if (folder) {
            QVERIFY(QDir().mkpath(path)); QVERIFY(QDir().mkpath(next));
            for (int i = 0; i < 400; ++i) put(path + "/f" + QString::number(i), 1);
            put(next + "/new", 30);
        } else {
            put(path, 12); put(next, 30);
        }
        const QString key = folder ? "Size" : "Checksum (MD5)";
        const QString sum = QString::fromLatin1(QCryptographicHash::hash(QByteArray(30, 'x'), QCryptographicHash::Md5).toHex());
        DetailsPane pane; pane.show();
        pane.showInfos({QFileInfo(path)}, root.path());
        // Completion is delivered by the event loop, so always after these renames.
        QVERIFY(QDir().rename(path, root.filePath("moved"))); QVERIFY(QDir().rename(next, path));
        QCOMPARE(value(pane, key), QString("Calculating…"));
        QTRY_VERIFY(value(pane, key) != QString("Calculating…"));
        QCOMPARE(value(pane, key), folder ? QString("30 B") : sum.left(4) + QString("…") + sum.right(4));
    }
    void selectionChangeAndCloseDuringScan() {
        QTemporaryDir root; const QString slow = root.filePath("slow"), other = root.filePath("other");
        QVERIFY(QDir().mkpath(slow)); QVERIFY(QDir().mkpath(other));
        for (int i = 0; i < 400; ++i) put(slow + "/f" + QString::number(i), 1);
        put(other + "/small", 3);
        auto *pane = new DetailsPane; pane->show();
        pane->showInfos({QFileInfo(slow)}, root.path());
        pane->showInfos({QFileInfo(other)}, root.path());
        QTRY_COMPARE(value(*pane, "Size"), QString("3 B"));
        QCOMPARE(value(*pane, "Contains"), QString("Files: 1 · Folders: 0"));
        pane->clearFolderSizes(); pane->showInfos({QFileInfo(slow)}, root.path());
        delete pane; QTest::qWait(30); // Worker completion must not access the deleted pane.
    }
};
QTEST_MAIN(DetailsTest)
#include "detailstest.moc"
