// SPDX-License-Identifier: GPL-3.0-or-later
#include "folderview.h"
#include <karyo/ui/style.h>
#include <karyo/ui/theme.h>
#include <QAbstractItemView>
#include <QDir>
#include <QFile>
#include <QLineEdit>
#include <QListView>
#include <QPointer>
#include <QTemporaryDir>
#include <QTreeView>
#include <QtTest>

class RenameTest : public QObject
{
    Q_OBJECT
    static bool touch(const QString &path)
    {
        QFile file(path);
        return file.open(QIODevice::WriteOnly);
    }
private Q_SLOTS:
    void initTestCase() { Karyo::Ui::applyStyle(); }

    void rename_data()
    {
        QTest::addColumn<bool>("icons");
        QTest::newRow("details") << false;
        QTest::newRow("icons") << true;
    }

    void rename()
    {
        QFETCH(bool, icons);
        QTemporaryDir directory;
        const QString original = directory.filePath(QStringLiteral("report.tar.gz"));
        QFile file(original); QVERIFY(file.open(QIODevice::WriteOnly)); file.write("safe data"); file.close();
        FolderView view;
        view.resize(900, 450);
        if (icons) view.setMode(FolderView::Mode::Icons);
        view.show(); view.setPath(directory.path());
        QTRY_COMPARE(view.itemCount(), 1);
        view.selectPath(original);
        view.renameSelected();
        auto *editor = view.findChild<QLineEdit *>(QStringLiteral("fileRenameEditor"));
        QTRY_VERIFY(editor && editor->isVisible());
        QCOMPARE(editor->text(), QStringLiteral("report.tar.gz"));
        QTRY_COMPARE(editor->selectedText(), QStringLiteral("report.tar"));
        const QImage editorPixels = editor->grab().toImage();
        QCOMPARE(editorPixels.pixelColor(editorPixels.width() - 4, editorPixels.height() - 4), Karyo::Ui::Theme::current().win);
        QVERIFY(editor->geometry().height() >= 24);
        QVERIFY(editor->geometry().width() >= 70);
        if (!icons) {
            QVERIFY(editor->geometry().left() >= 34); // beside the icon
            QVERIFY(editor->geometry().height() <= 30); // inside its own row
        }
        if (!qEnvironmentVariableIsEmpty("KARYO_FILES_QA_DIR"))
            view.grab().save(QDir(qEnvironmentVariable("KARYO_FILES_QA_DIR")).filePath(icons ? "rename-icons.png" : "rename-details.png"));
        QTest::keyClicks(editor, "renamed");
        QTest::keyClick(editor, Qt::Key_Return);
        QTRY_VERIFY(QFileInfo::exists(directory.filePath(QStringLiteral("renamed.gz"))));
        QVERIFY(!QFileInfo::exists(original));
        QFile contents(directory.filePath(QStringLiteral("renamed.gz")));
        QVERIFY(contents.open(QIODevice::ReadOnly)); QCOMPARE(contents.readAll(), QByteArray("safe data"));
        view.selectPath(contents.fileName()); view.renameSelected();
        editor = view.findChild<QLineEdit *>(QStringLiteral("fileRenameEditor"));
        QTRY_VERIFY(editor && editor->isVisible());
        QTest::keyClicks(editor, "cancelled"); QTest::keyClick(editor, Qt::Key_Escape);
        QVERIFY(QFileInfo::exists(contents.fileName()));
        QVERIFY(!QFileInfo::exists(directory.filePath(QStringLiteral("cancelled.gz"))));
    }

    void renameFollowsSelection_data() { rename_data(); }

    void renameFollowsSelection()
    {
        QFETCH(bool, icons);
        QTemporaryDir directory;
        const QString a = directory.filePath(QStringLiteral("a.txt"));
        const QString b = directory.filePath(QStringLiteral("b.txt"));
        const QString renamed = directory.filePath(QStringLiteral("renamed.txt"));
        for (const QString &path : {a, b}) {
            QFile file(path); QVERIFY(file.open(QIODevice::WriteOnly));
        }
        FolderView folder;
        folder.resize(900, 450);
        if (icons) folder.setMode(FolderView::Mode::Icons);
        folder.show(); folder.setPath(directory.path());
        QTRY_COMPARE(folder.itemCount(), 2);
        auto *view = icons ? static_cast<QAbstractItemView *>(folder.findChild<QListView *>())
                           : folder.findChild<QTreeView *>();
        QVERIFY(view);
        folder.selectPath(b);
        QTRY_COMPARE(folder.selectedPaths(), QStringList{b});
        const QPersistentModelIndex indexB = view->currentIndex();
        folder.selectPath(a);
        QTRY_COMPARE(folder.selectedPaths(), QStringList{a});
        view->selectionModel()->setCurrentIndex(indexB, QItemSelectionModel::NoUpdate);

        QStringList refreshed;
        connect(&folder, &FolderView::selectedPathRenamed, &folder, [&] { refreshed = folder.selectedPaths(); });
        QTest::keyClick(view, Qt::Key_F2);
        QPointer<QLineEdit> editor = folder.findChild<QLineEdit *>(QStringLiteral("fileRenameEditor"));
        QTRY_VERIFY(editor && editor->isVisible());
        QCOMPARE(editor->text(), QStringLiteral("a.txt"));
        QTRY_COMPARE(editor->selectedText(), QStringLiteral("a"));
        QTest::keyClicks(editor, "renamed");
        QTest::keyClick(editor, Qt::Key_Return);
        QTRY_VERIFY(QFileInfo::exists(renamed));
        QVERIFY(!QFileInfo::exists(a));
        QVERIFY(QFileInfo::exists(b));
        QCOMPARE(refreshed, QStringList{renamed});

        QTRY_VERIFY(!editor);
        view->selectionModel()->clearSelection();
        view->selectionModel()->setCurrentIndex(indexB, QItemSelectionModel::NoUpdate);
        QTest::keyClick(view, Qt::Key_F2);
        folder.renameSelected();
        QVERIFY(!folder.findChild<QLineEdit *>(QStringLiteral("fileRenameEditor")));
    }

    void laterSelectionReplacesPendingOne()
    {
        QTemporaryDir directory;
        const QString a = directory.filePath(QStringLiteral("a.txt"));
        const QString b = directory.filePath(QStringLiteral("b.txt"));
        QVERIFY(touch(a) && touch(b));
        FolderView folder;
        folder.show(); folder.setPath(directory.path());
        QTRY_COMPARE(folder.itemCount(), 2);
        folder.setFilter(QStringLiteral("a.txt"));
        QTRY_COMPARE(folder.itemCount(), 1);
        folder.selectPath(b, true); // hidden by the filter, so it has to wait
        folder.selectAll();
        QTRY_COMPARE(folder.selectedPaths(), QStringList{a});
        folder.setFilter(QString());
        QVERIFY(touch(directory.filePath(QStringLiteral("c.txt"))));
        QTRY_COMPARE(folder.itemCount(), 3);
        QTest::qWait(50); // let the queued insertion handler run
        QCOMPARE(folder.selectedPaths(), QStringList{a});
        QVERIFY(!folder.findChild<QLineEdit *>(QStringLiteral("fileRenameEditor")));
    }

    void missingItemKeepsOthersSelectable()
    {
        QTemporaryDir directory;
        const QString file = directory.filePath(QStringLiteral("kept.txt"));
        QVERIFY(touch(file));
        FolderView folder;
        folder.show(); folder.setPath(directory.path());
        QTemporaryDir other;
        const QString outside = other.filePath(QStringLiteral("other.txt"));
        QVERIFY(touch(outside));
        folder.selectPaths({directory.filePath(QStringLiteral("gone.part")), outside, file});
        QTRY_COMPARE(folder.selectedPaths(), QStringList{file});
    }

    void returnedFolderIsListedAndWatchedAgain()
    {
        QTemporaryDir directory;
        const QString volume = directory.filePath(QStringLiteral("volume"));
        const QString away = directory.filePath(QStringLiteral("away"));
        QVERIFY(QDir().mkpath(volume));
        QVERIFY(touch(volume + QStringLiteral("/old.txt")));
        FolderView folder;
        folder.show(); folder.setPath(volume);
        auto *tree = folder.findChild<QTreeView *>();
        const auto names = [tree] {
            QStringList result;
            const QModelIndex root = tree->rootIndex();
            for (int row = 0; row < tree->model()->rowCount(root); ++row)
                result.append(tree->model()->index(row, 0, root).data().toString());
            return result;
        };
        QTRY_COMPARE(names(), QStringList{QStringLiteral("old.txt")});
        QVERIFY(QDir().rename(volume, away));
        QTest::qWait(500); // let the model notice the removal
        QVERIFY(QFile::remove(away + QStringLiteral("/old.txt")));
        QVERIFY(touch(away + QStringLiteral("/new.txt")));
        QVERIFY(QDir().rename(away, volume));
        QTRY_COMPARE(names(), QStringList{QStringLiteral("new.txt")});
        QCOMPARE(folder.path(), volume);
        QVERIFY(touch(volume + QStringLiteral("/newer.txt")));
        QTRY_COMPARE(names().size(), 2);
    }

    void historyKeepsMissingFolders()
    {
        QTemporaryDir directory;
        const QString first = directory.filePath(QStringLiteral("first"));
        const QString gone = directory.filePath(QStringLiteral("gone"));
        const QString last = directory.filePath(QStringLiteral("last"));
        for (const QString &path : {first, gone, last})
            QVERIFY(QDir().mkpath(path));
        FolderView folder;
        folder.setPath(first); folder.setPath(gone); folder.setPath(last);
        QVERIFY(QDir().rmdir(gone));
        folder.back();
        QCOMPARE(folder.path(), first);
        QVERIFY(!folder.canGoBack());
        folder.forward();
        QCOMPARE(folder.path(), last);
        QVERIFY(!folder.canGoForward());
        QVERIFY(QDir().mkpath(gone));
        folder.back();
        QCOMPARE(folder.path(), gone);

        // Nothing to go back to: the place and the history stay as they are.
        FolderView other;
        other.setPath(gone); other.setPath(last);
        QVERIFY(QDir().rmdir(gone));
        other.back();
        QCOMPARE(other.path(), last);
        QVERIFY(other.canGoBack());
        QVERIFY(!other.canGoForward());
    }

    void upLeavesRemovedTree()
    {
        QTemporaryDir directory;
        const QString nested = directory.filePath(QStringLiteral("volume/a/b"));
        QVERIFY(QDir().mkpath(nested));
        FolderView folder;
        folder.setPath(nested);
        QVERIFY(QDir(directory.filePath(QStringLiteral("volume"))).removeRecursively());
        folder.up();
        QCOMPARE(folder.path(), directory.path());
    }

    void folderAndDotfileSelection()
    {
        QTemporaryDir directory;
        QVERIFY(QDir(directory.path()).mkdir(QStringLiteral("project.v2")));
        QFile hidden(directory.filePath(QStringLiteral(".profile"))); QVERIFY(hidden.open(QIODevice::WriteOnly)); hidden.close();
        FolderView view; view.resize(900,450); view.show(); view.setShowHidden(true); view.setPath(directory.path());
        QTRY_COMPARE(view.itemCount(), 2);
        for (const QString &name : {QStringLiteral("project.v2"), QStringLiteral(".profile")}) {
            view.selectPath(directory.filePath(name)); view.renameSelected();
            auto *editor = view.findChild<QLineEdit *>(QStringLiteral("fileRenameEditor"));
            QTRY_VERIFY(editor && editor->isVisible());
            QCOMPARE(editor->selectedText(), name);
            QTest::keyClick(editor, Qt::Key_Escape);
            QCoreApplication::sendPostedEvents(nullptr, QEvent::DeferredDelete);
        }
    }
};
QTEST_MAIN(RenameTest)
#include "renametest.moc"
