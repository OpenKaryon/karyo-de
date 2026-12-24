// SPDX-License-Identifier: GPL-3.0-or-later
#include "detailspane.h"
#include "fileswindow.h"
#include "folderview.h"
#include "places.h"
#include <karyo/ui/style.h>
#include <karyo/ui/desktopentry.h>
#include <QAbstractButton>
#include <QDBusPendingCallWatcher>
#include <QDir>
#include <QFile>
#include <QLabel>
#include <QMenu>
#include <QMessageBox>
#include <QScopeGuard>
#include <QMimeDatabase>
#include <QShortcut>
#include <QTemporaryDir>
#include <QStackedWidget>
#include <QTimer>
#include <QTreeView>
#include <QUrl>
#include <QtTest>

#include <unistd.h>

class ArchiveHandlerTest : public QObject
{
    Q_OBJECT

    // In the drive tests a temporary folder stands for the top of another mounted drive.
    static void mountDrive(FilesWindow &window, const QString &path)
    {
        auto *places = window.findChild<Places *>();
        QVERIFY(places);
        // The sidebar tests cover UDisks discovery. Here the synthetic drive
        // replaces it, including when there is no system bus at all.
        for (auto *watcher : places->findChildren<QDBusPendingCallWatcher *>())
            watcher->disconnect(places);
        places->m_usbRefreshPending = true;
        places->m_usbVolumes.append({QStringLiteral("fixture"), QByteArray("test"), QStringLiteral("Drive"), path});
        places->rebuild();
    }
    static bool put(const QString &path, const QByteArray &bytes)
    {
        QFile file(path);
        return QDir().mkpath(QFileInfo(path).path()) && file.open(QIODevice::WriteOnly)
            && file.write(bytes) == bytes.size();
    }
    static QByteArray contents(const QString &path)
    {
        QFile file(path);
        return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
    }
    static QAbstractButton *button(const FilesWindow &window, const QString &text)
    {
        for (auto *candidate : window.findChildren<QAbstractButton *>())
            if (candidate->text() == text)
                return candidate;
        return nullptr;
    }
    static void select(FolderView *view, const QString &path)
    {
        view->selectPath(path);
        QTRY_COMPARE(view->selectedPaths(), QStringList{path});
    }

private Q_SLOTS:
    void nestedTrashRestoreUsesTopLevelMetadata()
    {
        QTemporaryDir root;
        QVERIFY(root.isValid());
        const auto previous = qgetenv("XDG_DATA_HOME");
        auto reset = qScopeGuard([&] {
            if (previous.isNull())
                qunsetenv("XDG_DATA_HOME");
            else
                qputenv("XDG_DATA_HOME", previous);
        });
        qputenv("XDG_DATA_HOME", root.path().toUtf8());
        const QString files = root.filePath("Trash/files");
        const QString info = root.filePath("Trash/info");
        QVERIFY(QDir().mkpath(files + "/folder"));
        QVERIFY(QDir().mkpath(info));
        auto put = [](const QString &path, const QByteArray &bytes) {
            QFile f(path);
            return f.open(QIODevice::WriteOnly) && f.write(bytes) == bytes.size();
        };
        QVERIFY(put(files + "/report", "first"));
        QVERIFY(put(files + "/folder/report", "second"));
        QVERIFY(put(info + "/report.trashinfo", "[Trash Info]\nPath=" + root.path().toUtf8() + "/A/report\n"));
        QVERIFY(put(info + "/folder.trashinfo", "[Trash Info]\nPath=" + root.path().toUtf8() + "/B/folder\n"));
        FilesWindow window;
        window.openTab(files + "/folder");
        window.show();
        auto *view = window.findChildren<FolderView *>().last();
        const auto restore = [&](const QString &path) {
            view->selectPath(path);
            QTRY_COMPARE(view->selectedPaths(), QStringList{path});
            view->contextMenuRequested(QPoint(10, 10), true);
            auto *menu = qobject_cast<QMenu *>(QApplication::activePopupWidget());
            QVERIFY(menu);
            for (auto *action : menu->actions()) {
                if (action->text() == "Restore") {
                    action->trigger();
                    menu->close();
                    return;
                }
            }
            QFAIL("Restore action missing");
        };
        restore(files + "/folder/report");
        QVERIFY(QFile::exists(root.filePath("B/folder/report")));
        QVERIFY(QFile::exists(info + "/report.trashinfo"));
        QVERIFY(QFile::exists(info + "/folder.trashinfo"));
        view->setPath(files);
        restore(files + "/report");
        QVERIFY(QFile::exists(root.filePath("A/report")));
        QVERIFY(!QFile::exists(info + "/report.trashinfo"));
        QVERIFY(QFile::exists(info + "/folder.trashinfo"));
    }

    void driveTrashRestoresToItsDrive_data()
    {
        QTest::addColumn<QString>("trash");
        QTest::newRow("user folder") << QStringLiteral("/.Trash-%1").arg(::geteuid());
        QTest::newRow("shared folder") << QStringLiteral("/.Trash/%1").arg(::geteuid());
    }

    void driveTrashRestoresToItsDrive()
    {
        QFETCH(QString, trash);
        QTemporaryDir drive;
        QVERIFY(drive.isValid());
        const QString files = drive.path() + trash + "/files", info = drive.path() + trash + "/info";
        const QString name = QStringLiteral("Отчёт #1 100%.txt");
        QVERIFY(put(files + "/report", "report"));
        QVERIFY(put(info + "/report.trashinfo", "[Trash Info]\nPath=docs/" + QUrl::toPercentEncoding(name) + "\n"));
        QVERIFY(put(files + "/note.txt", "trashed"));
        QVERIFY(put(info + "/note.txt.trashinfo", "[Trash Info]\nPath=note.txt\n"));
        QVERIFY(put(drive.filePath("note.txt"), "current"));
        QVERIFY(put(files + "/folder/inner.txt", "inner"));
        QVERIFY(put(info + "/folder.trashinfo", "[Trash Info]\nPath=folder\n"));

        FilesWindow window;
        mountDrive(window, drive.path());
        window.openTab(files);
        window.show();
        QCOMPARE(window.windowTitle(), QString("Trash"));
        auto *restore = button(window, "Restore");
        QVERIFY(restore && restore->isVisible());
        auto *view = window.findChildren<FolderView *>().last();

        select(view, files + "/report");
        restore->click();
        QCOMPARE(contents(drive.filePath("docs/" + name)), QByteArray("report"));
        QVERIFY(!QFile::exists(files + "/report"));
        QVERIFY(!QFile::exists(info + "/report.trashinfo"));

        select(view, files + "/note.txt");
        restore->click();
        QCOMPARE(contents(drive.filePath("note.txt")), QByteArray("current"));
        QCOMPARE(contents(drive.filePath("note (2).txt")), QByteArray("trashed"));

        view->setPath(files + "/folder");
        select(view, files + "/folder/inner.txt");
        restore->click();
        QCOMPARE(contents(drive.filePath("folder/inner.txt")), QByteArray("inner"));
        QVERIFY(QFile::exists(info + "/folder.trashinfo"));
    }

    void driveTrashDoesNotRestoreElsewhere_data()
    {
        QTest::addColumn<QString>("original"); // OUTSIDE is a folder beside the drive.
        QTest::newRow("empty") << "";
        QTest::newRow("parent") << "../outside/item";
        QTest::newRow("absolute") << "OUTSIDE/item";
        QTest::newRow("link") << "link/item";
    }

    void driveTrashDoesNotRestoreElsewhere()
    {
        QFETCH(QString, original);
        QTemporaryDir root;
        QVERIFY(root.isValid());
        const QString drive = root.filePath("drive"), outside = root.filePath("outside");
        const QString trash = drive + QStringLiteral("/.Trash-%1").arg(::geteuid());
        const QString item = trash + "/files/item", info = trash + "/info/item.trashinfo";
        original.replace("OUTSIDE", outside);
        QVERIFY(put(item, "item"));
        QVERIFY(put(info, "[Trash Info]\nPath=" + original.toUtf8() + "\n"));
        QVERIFY(QDir().mkpath(outside));
        QVERIFY(QFile::link(outside, drive + "/link"));

        FilesWindow window;
        mountDrive(window, drive);
        window.openTab(trash + "/files");
        window.show();
        auto *restore = button(window, "Restore");
        QVERIFY(restore);
        select(window.findChildren<FolderView *>().last(), item);
        restore->click();
        QCOMPARE(contents(item), QByteArray("item"));
        QVERIFY(QFile::exists(info));
        QVERIFY(QDir(outside).isEmpty());
    }

    void deleteDoesNotTrashADrivesItemsAgain()
    {
        QTemporaryDir root;
        QVERIFY(root.isValid());
        const auto previous = qgetenv("XDG_DATA_HOME");
        const auto reset = qScopeGuard([&] {
            if (previous.isNull())
                qunsetenv("XDG_DATA_HOME");
            else
                qputenv("XDG_DATA_HOME", previous);
        });
        qputenv("XDG_DATA_HOME", root.filePath("data").toUtf8());
        const QString home = root.filePath("data/Trash/files");
        const QString trash = root.filePath("drive") + QStringLiteral("/.Trash-%1").arg(::geteuid());
        const QString item = trash + "/files/item", info = trash + "/info/item.trashinfo";
        const QByteArray metadata = "[Trash Info]\nPath=item\n";
        QVERIFY(QDir().mkpath(home));
        QVERIFY(put(item, "item"));
        QVERIFY(put(info, metadata));

        FilesWindow window;
        mountDrive(window, root.filePath("drive"));
        window.openTab(home);
        window.show();
        auto *empty = button(window, "Empty Trash");
        QVERIFY(empty && empty->isVisible());
        auto *view = window.findChildren<FolderView *>().last();
        view->setPath(trash + "/files");
        QVERIFY(empty->isHidden()); // It empties the home Trash only.
        select(view, item);

        view->contextMenuRequested(QPoint(10, 10), true);
        auto *menu = qobject_cast<QMenu *>(QApplication::activePopupWidget());
        QVERIFY(menu);
        QStringList actions;
        for (const auto *action : menu->actions())
            actions.append(action->text());
        menu->close();
        QVERIFY(actions.contains("Restore"));
        QVERIFY(!actions.contains("Move to Trash"));
        QVERIFY(!actions.contains("Delete permanently"));

        // Agrees to delete for good if that is asked, and tells whether it was.
        const auto press = [&window](const QString &keys) {
            bool asked = false;
            QTimer::singleShot(0, &window, [&asked] {
                if (auto *question = qobject_cast<QMessageBox *>(QApplication::activeModalWidget())) {
                    asked = true;
                    question->button(QMessageBox::Yes)->click();
                }
            });
            for (auto *shortcut : window.findChildren<QShortcut *>())
                if (shortcut->key() == QKeySequence(keys))
                    Q_EMIT shortcut->activated();
            QCoreApplication::processEvents();
            return asked;
        };
        QVERIFY(!press("Delete"));
        QCOMPARE(QDir(trash + "/files").entryList(QDir::Files), QStringList{"item"});
        QCOMPARE(contents(info), metadata);
        QVERIFY(QDir(home).isEmpty());

        QVERIFY(press("Shift+Delete"));
        QTRY_VERIFY(!QFile::exists(info));
        QVERIFY(!QFile::exists(item));
    }

    void detailsOpenOnNavigationAndItemClick()
    {
        QTemporaryDir root;
        QVERIFY(root.isValid());
        const QString child = root.filePath(QStringLiteral("child"));
        QVERIFY(QDir().mkpath(child));

        FilesWindow window;
        window.openTab(root.path());
        window.show();
        auto *pane = window.findChild<DetailsPane *>();
        auto *folder = window.findChild<FolderView *>();
        auto *tree = folder->findChild<QTreeView *>();
        QVERIFY(pane->isVisible());

        pane->hide();
        folder->setPath(child);
        QVERIFY(pane->isVisible());
        folder->setMode(FolderView::Mode::Details);
        folder->setPath(root.path());
        folder->selectPath(child);
        QTRY_COMPARE(folder->selectedPaths(), QStringList{child});
        const auto row = tree->selectionModel()->selectedRows().first();
        const QPoint item = tree->visualRect(row).center();
        QVERIFY(tree->viewport()->rect().contains(item));
        pane->hide();
        QTest::mouseClick(tree->viewport(), Qt::LeftButton, Qt::NoModifier, item);
        QVERIFY(pane->isVisible());
    }

    void folderDetailsReuseSubtreeTotals()
    {
        QTemporaryDir root;
        QVERIFY(root.isValid());
        const QString parent = root.filePath(QStringLiteral("parent"));
        const QString child = parent + QStringLiteral("/child");
        QVERIFY(QDir().mkpath(child));
        const auto write = [](const QString &path, const QByteArray &bytes) {
            QFile file(path);
            return file.open(QIODevice::WriteOnly) && file.write(bytes) == bytes.size();
        };
        QVERIFY(write(parent + QStringLiteral("/visible"), "abc"));
        QVERIFY(write(child + QStringLiteral("/.hidden"), "12345"));
        QVERIFY(QFile::link(parent, child + QStringLiteral("/cycle")));

        DetailsPane pane;
        const auto contains = [&pane](const QString &text) {
            for (const auto *label : pane.findChildren<QLabel *>()) {
                if (label->text() == text)
                    return true;
            }
            return false;
        };
        pane.show();
        pane.showInfos({}, parent);
        QVERIFY(!contains(QStringLiteral("Calculating…")));
        pane.showInfos({QFileInfo(parent)}, root.path());
        QTRY_VERIFY(contains(QStringLiteral("8 B")));
        QVERIFY(contains(QStringLiteral("Files: 2 · Folders: 1")));

        QVERIFY(write(child + QStringLiteral("/new"), "1234567"));
        pane.showInfos({}, parent);
        pane.showInfos({QFileInfo(child)}, parent);
        QVERIFY(contains(QStringLiteral("5 B")));
        QVERIFY(contains(QStringLiteral("Files: 1 · Folders: 0")));

        pane.clearFolderSizes();
        pane.showInfos({QFileInfo(child)}, parent);
        QTRY_VERIFY(contains(QStringLiteral("12 B")));
        QVERIFY(contains(QStringLiteral("Files: 2 · Folders: 0")));
    }


    void contextMenuLaunchesCreationWithLiteralSelection()
    {
        QTemporaryDir root; QVERIFY(root.isValid());
        const QByteArray oldPath = qgetenv("PATH");
        auto restore = qScopeGuard([&] { qputenv("PATH", oldPath); qunsetenv("KARYO_CREATE_RECORD"); });
        const QString record = root.filePath("arguments");
        qputenv("KARYO_CREATE_RECORD", record.toUtf8());
        auto write = [](const QString &path, const QByteArray &data) {
            QFile file(path); return file.open(QIODevice::WriteOnly) && file.write(data) == data.size();
        };
        const QString launcher = root.filePath("karyo-archive");
        QVERIFY(write(launcher, "#!/bin/sh\nprintf '%s\\0' \"$@\" > \"$KARYO_CREATE_RECORD\"\n"));
        QVERIFY(QFile::setPermissions(launcher, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner));
        qputenv("PATH", root.path().toUtf8() + ':' + oldPath);
        const QString first = root.filePath(QStringLiteral("имя с пробелом.txt"));
        const QString second = root.filePath(QStringLiteral("-name;literal\nfile.txt"));
        QVERIFY(write(first, "one")); QVERIFY(write(second, "two"));
        FilesWindow window; window.openTab(root.path()); window.show();
        auto *folder = window.findChildren<FolderView *>().last();
        folder->selectPaths({first, second}); QTRY_COMPARE(folder->selectedPaths().size(), 2);
        const QStringList selected = folder->selectedPaths();
        folder->contextMenuRequested(QPoint(10, 10), true);
        auto *action = window.findChild<QAction *>("addToArchive"); QVERIFY(action);
        action->trigger();
        for (auto *menu : window.findChildren<QMenu *>()) menu->close();
        QTRY_VERIFY(QFileInfo::exists(record)); QFile arguments(record); QVERIFY(arguments.open(QIODevice::ReadOnly));
        QByteArray expected("--create\0--\0", 12);
        for (const QString &path : selected) { expected += path.toUtf8(); expected += '\0'; }
        QCOMPARE(arguments.readAll(), expected);
    }
    void openArchiveUsesGuiAndHonorsRealUserHandler()
    {
        QTemporaryDir root;
        const QString data = root.filePath(QStringLiteral("data"));
        const QString config = root.filePath(QStringLiteral("config"));
        QVERIFY(QDir().mkpath(data + QStringLiteral("/applications")));
        QVERIFY(QDir().mkpath(config));
        qputenv("XDG_DATA_HOME", data.toUtf8());
        qputenv("XDG_DATA_DIRS", QByteArray("/usr/share"));
        qputenv("XDG_CONFIG_HOME", config.toUtf8());
        const QString record = root.filePath(QStringLiteral("launched"));
        qputenv("KARYO_ARCHIVE_RECORD", record.toUtf8());
        auto write = [](const QString &path, const QByteArray &text) {
            QFile file(path);
            return file.open(QIODevice::WriteOnly) && file.write(text) == text.size();
        };
        const QString launcher = root.filePath(QStringLiteral("launcher"));
        QVERIFY(write(launcher, "#!/bin/sh\nprintf '%s\\n' \"$@\" >> \"$KARYO_ARCHIVE_RECORD\"\n[ \"$1\" != archive ] || sleep 0.8\n"));
        QVERIFY(QFile::setPermissions(launcher, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner));
        auto entry = [&](const QString &id, const QString &kind, const QString &mime) {
            return write(data + QStringLiteral("/applications/") + id,
                QStringLiteral("[Desktop Entry]\nType=Application\nName=%1\nExec=\"%2\" %1 %F\nMimeType=%3;\n")
                    .arg(kind, launcher, mime).toUtf8());
        };
        QVERIFY(entry(QStringLiteral("karyo-archive.desktop"), QStringLiteral("archive"), QStringLiteral("application/x-compressed-tar")));
        QVERIFY(entry(QStringLiteral("browser.desktop"), QStringLiteral("browser"), QStringLiteral("text/html")));
        const QString archive = root.filePath(QStringLiteral("sample archive.tar.gz"));
        QVERIFY(write(archive, "fixture"));
        const QString mime = QMimeDatabase().mimeTypeForFile(archive).name();
        QVERIFY(!mime.isEmpty());
        const QString defaults = config + QStringLiteral("/mimeapps.list");
        QVERIFY(write(defaults, QStringLiteral("[Default Applications]\n%1=browser.desktop;\n").arg(mime).toUtf8()));
        Karyo::Ui::applyStyle();
        FilesWindow window;
        window.openTab(root.path()); window.show();
        const auto folders = window.findChildren<FolderView *>();
        QVERIFY(!folders.isEmpty());
        folders.last()->fileActivated(archive);
        const auto *stack = window.findChild<QStackedWidget *>();
        QVERIFY(stack);
        QCOMPARE(stack->cursor().shape(), Qt::BusyCursor);
        folders.last()->fileActivated(archive);
        QTRY_VERIFY(stack->cursor().shape() != Qt::BusyCursor);
        QTRY_VERIFY(QFileInfo::exists(record));
        QFile result(record); QVERIFY(result.open(QIODevice::ReadOnly));
        QCOMPARE(result.readAll(), QStringLiteral("archive\n%1\n").arg(archive).toUtf8());
        result.close(); QVERIFY(QFile::remove(record));
        QVERIFY(entry(QStringLiteral("preferred.desktop"), QStringLiteral("preferred"), mime));
        QVERIFY(write(defaults, QStringLiteral("[Default Applications]\n%1=preferred.desktop;\n").arg(mime).toUtf8()));
        const auto preferred = DesktopEntry::defaultFor(mime);
        QVERIFY(preferred);
        QCOMPARE(preferred->id, QStringLiteral("preferred.desktop"));
        QCOMPARE(preferred->mimeTypes.join(QLatin1Char(';')), mime);
        folders.last()->fileActivated(archive);
        QTRY_VERIFY(QFileInfo::exists(record));
        QVERIFY(result.open(QIODevice::ReadOnly));
        QCOMPARE(result.readAll(), QStringLiteral("preferred\n%1\n").arg(archive).toUtf8());
        QVERIFY(!window.isMinimized());
    }
};
QTEST_MAIN(ArchiveHandlerTest)
#include "archivehandlertest.moc"
