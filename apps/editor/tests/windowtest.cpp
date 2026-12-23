// SPDX-License-Identifier: GPL-3.0-or-later
#include "editorwindow.h"
#include "buffer.h"
#include "codeeditor.h"
#include "filedialog.h"
#include <karyo/ui/style.h>
#include <QApplication>
#include <QAction>
#include <QAbstractButton>
#include <QAbstractItemView>
#include <QComboBox>
#include <QMessageBox>
#include <QLockFile>
#include <QLineEdit>
#include <QPointer>
#include <QScopeGuard>
#include <QTimer>
#include <QDBusConnection>
#include <QDir>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QProcess>
#include <QTemporaryDir>
#include <QTextCursor>
#include <QTextDocument>
#include <QToolButton>
#include <QtTest>

#include <functional>

class WindowTest : public QObject
{
    Q_OBJECT
    void write(const QString &path, const QByteArray &data)
    {
        QDir().mkpath(QFileInfo(path).absolutePath());
        QFile file(path);
        QVERIFY(file.open(QIODevice::WriteOnly));
        QCOMPARE(file.write(data), qint64(data.size()));
    }
    QString dataDir(const QTemporaryDir &root)
    {
        qputenv("XDG_DATA_HOME", root.path().toUtf8());
        return root.filePath("openkaryon/openkaryon-editor");
    }
    QByteArray read(const QString &path)
    {
        QFile file(path);
        return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
    }
    void trigger(const EditorWindow &window, const QKeySequence &keys)
    {
        for (auto *action : window.findChildren<QAction *>()) {
            if (action->shortcut() == keys) {
                action->trigger();
                return;
            }
        }
        QFAIL("No action has this shortcut");
    }
    // Runs action and clicks a button of the message box it opens. A box
    // without that button is rejected; false when the button was not found.
    bool answer(const QString &text, const std::function<void()> &action)
    {
        bool clicked = false;
        QTimer timer;
        timer.setSingleShot(true);
        connect(&timer, &QTimer::timeout, this, [&] {
            auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
            if (!box) {
                if (auto *modal = QApplication::activeModalWidget())
                    modal->close();
                return;
            }
            for (auto *button : box->buttons()) {
                if (button->text().remove('&') == text) {
                    clicked = true;
                    button->click();
                    return;
                }
            }
            box->reject();
        });
        timer.start(0);
        action();
        return clicked;
    }
    void clickNotice(const EditorWindow &window, const QString &text)
    {
        for (auto *button : window.findChildren<QAbstractButton *>()) {
            if (button->text() == text) {
                button->click();
                return;
            }
        }
        QFAIL("No notice has this button");
    }
private Q_SLOTS:
    void fileDialogAlsoThemesSidebarPathAndNavigation()
    {
        QTemporaryDir root;
        EditorFileDialog dialog(nullptr, "Save as", root.filePath("notes.txt"), QFileDialog::AcceptSave);
        dialog.show();
        for (const char *name : {"backButton", "forwardButton", "toParentButton", "newFolderButton",
                                 "listModeButton", "detailModeButton"}) {
            auto *button = dialog.findChild<QToolButton *>(QString::fromLatin1(name));
            QVERIFY2(button, name);
            QVERIFY2(button->icon().name().startsWith(QStringLiteral("karyo:")), name);
        }
        auto *sidebar = dialog.findChild<QAbstractItemView *>(QStringLiteral("sidebar"));
        QVERIFY(sidebar);
        QCOMPARE(sidebar->iconSize(), QSize(16, 16));
        auto *files = dialog.findChild<QAbstractItemView *>(QStringLiteral("treeView"));
        QVERIFY(files);
        QCOMPARE(files->iconSize(), QSize(20, 20));
        QTRY_VERIFY(sidebar->model()->rowCount() > 0);
        const int homeRow = dialog.sidebarUrls().indexOf(QUrl::fromLocalFile(QDir::homePath()));
        QVERIFY(homeRow >= 0);
        QCOMPARE(sidebar->model()->index(homeRow, 0).data().toString(), QStringLiteral("Home"));
        for (int row = 0; row < sidebar->model()->rowCount(); ++row) {
            const auto icon = qvariant_cast<QIcon>(sidebar->model()->index(row, 0).data(Qt::DecorationRole));
            QTRY_VERIFY(icon.name().startsWith(QStringLiteral("karyo:")));
        }
        auto *location = dialog.findChild<QComboBox *>(QStringLiteral("lookInCombo"));
        QVERIFY(location);
        QTRY_VERIFY(qvariant_cast<QIcon>(location->currentData(Qt::DecorationRole)).name().startsWith(QStringLiteral("karyo:")));
        dialog.close();
    }
    void saveAsUsesCompactFilesPresentationAndKeepsCancellationSafe()
    {
        QTemporaryDir root;
        dataDir(root);
        EditorWindow window;
        window.newUntitled();
        window.show();
        auto *buffer = window.findChild<Buffer *>();
        QVERIFY(buffer);
        QTextCursor(buffer->document()).insertText(QString::fromUtf8("Unsaved text — пример"));
        QAction *saveAs = nullptr;
        for (auto *action : window.findChildren<QAction *>()) {
            if (action->shortcut() == QKeySequence(QStringLiteral("Ctrl+Shift+S")))
                saveAs = action;
        }
        QVERIFY(saveAs);
        bool seen = false;
        QTimer::singleShot(0, &window, [&] {
            auto *dialog = qobject_cast<QFileDialog *>(QApplication::activeModalWidget());
            if (!dialog) return;
            seen = true;
            QCOMPARE(dialog->font().pixelSize(), 13);
            QVERIFY(dialog->testOption(QFileDialog::DontUseNativeDialog));
            QVERIFY(!dialog->testOption(QFileDialog::DontConfirmOverwrite));
            QCOMPARE(dialog->viewMode(), QFileDialog::Detail);
            QVERIFY(qobject_cast<Karyo::Ui::KaryoStyle *>(dialog->style()));
            dialog->reject();
        });
        saveAs->trigger();
        QVERIFY(seen);
        QVERIFY(buffer->path().isEmpty());
        QVERIFY(buffer->isModified());
        const QString target = root.filePath(QString::fromUtf8("new notes пример.txt"));
        QTimer::singleShot(0, &window, [&] {
            auto *dialog = qobject_cast<QFileDialog *>(QApplication::activeModalWidget());
            if (!dialog) return;
            dialog->selectFile(target);
            QMetaObject::invokeMethod(dialog, "accept");
        });
        saveAs->trigger();
        QCOMPARE(buffer->path(), target);
        QVERIFY(!buffer->isModified());
        QFile saved(target);
        QVERIFY(saved.open(QIODevice::ReadOnly));
        QCOMPARE(QString::fromUtf8(saved.readAll()), buffer->text());
        window.close();
    }
    void failedRecoveryWriteKeepsTheWindowAndRetries_data()
    {
        QTest::addColumn<QString>("blocked");
        QTest::newRow("buffers") << QStringLiteral("buffers");
        QTest::newRow("session") << QStringLiteral("session.json");
    }
    void failedRecoveryWriteKeepsTheWindowAndRetries()
    {
        QFETCH(QString, blocked);
        QTemporaryDir root;
        const QString data = dataDir(root);
        const QString path = data + "/" + blocked;
        if (blocked == "buffers")
            write(path, "occupied");
        else
            QVERIFY(QDir().mkpath(path));
        EditorWindow window;
        window.newUntitled();
        window.show();
        auto *buffer = window.findChild<Buffer *>();
        QVERIFY(buffer);
        QTextCursor(buffer->document()).insertText("draft to retain");
        QTimer dismiss;
        dismiss.setSingleShot(true);
        connect(&dismiss, &QTimer::timeout, &window, [] {
            if (auto *modal = QApplication::activeModalWidget())
                modal->close();
        });
        dismiss.start(0);
        QVERIFY(!window.close());
        QVERIFY(window.isVisible());
        QCOMPARE(buffer->text(), QString("draft to retain"));
        if (blocked == "buffers") {
            QVERIFY(!QFile::exists(data + "/session.json"));
            QVERIFY(QFile::remove(path));
        } else {
            QVERIFY(QDir().rmdir(path));
        }
        QVERIFY(window.close());
        EditorWindow next;
        QVERIFY(next.restoreSession());
        QCOMPARE(next.findChildren<Buffer *>().size(), 1);
        QCOMPARE(next.findChild<Buffer *>()->text(), QString("draft to retain"));
        QVERIFY(next.close());
    }

    void continuousTypingStillCheckpoints()
    {
        QTemporaryDir root;
        const QString data = dataDir(root);
        EditorWindow window;
        window.newUntitled();
        auto *buffer = window.findChild<Buffer *>();
        QVERIFY(buffer);
        QTextCursor cursor(buffer->document());
        for (int i = 0; i < 12 && !QFile::exists(data + "/session.json"); ++i) {
            cursor.insertText("x");
            QTest::qWait(150);
        }
        QVERIFY(QFile::exists(data + "/session.json"));
        QVERIFY(window.close());
    }

    void failedIndexPreservesLastPublishedDraft()
    {
        QTemporaryDir root;
        const QString data = dataDir(root);
        EditorWindow window;
        window.newUntitled();
        auto *buffer = window.findChild<Buffer *>();
        QVERIFY(buffer);
        QTextCursor cursor(buffer->document());
        cursor.insertText("before");
        const QString index = data + "/session.json";
        QTRY_VERIFY_WITH_TIMEOUT(QFile::exists(index), 3500);
        QVERIFY(QFile::rename(index, index + ".previous"));
        QVERIFY(QDir().mkdir(index));
        cursor.insertText(" after");
        QTimer::singleShot(0, &window, [] {
            if (auto *modal = QApplication::activeModalWidget())
                modal->close();
        });
        QVERIFY(!window.close());
        QVERIFY(QDir().rmdir(index));
        QVERIFY(QFile::rename(index + ".previous", index));
        {
            EditorWindow previous;
            QVERIFY(previous.restoreSession());
            QCOMPARE(previous.findChild<Buffer *>()->text(), QString("before"));
        }
        QVERIFY(window.close());
        EditorWindow next;
        QVERIFY(next.restoreSession());
        QCOMPARE(next.findChild<Buffer *>()->text(), QString("before after"));
    }

    void saveAllProtectsExternalChanges_data()
    {
        QTest::addColumn<QString>("mode");
        for (const char *name : {"overwrite", "appeared", "deleted", "preserved-time", "replace"})
            QTest::newRow(name) << QString::fromLatin1(name);
    }

    void saveAllProtectsExternalChanges()
    {
        QFETCH(QString, mode);
        QTemporaryDir root;
        dataDir(root);
        const QString path = root.filePath("note.txt");
        if (mode != "appeared")
            write(path, "old");
        EditorWindow window;
        window.openFiles({path});
        auto *buffer = window.findChild<Buffer *>();
        QVERIFY(buffer);
        QTextCursor(buffer->document()).insertText("draft");
        window.newUntitled();
        const QDateTime stamp = QFileInfo(path).lastModified();
        if (mode == "deleted") {
            QVERIFY(QFile::remove(path));
        } else if (mode == "preserved-time") {
            write(path, "new");
            QFile external(path);
            QVERIFY(external.open(QIODevice::ReadWrite));
            QVERIFY(external.setFileTime(stamp, QFileDevice::FileModificationTime));
        } else {
            write(path, "external");
        }
        bool prompted = false;
        QTimer answer;
        answer.setSingleShot(true);
        connect(&answer, &QTimer::timeout, &window, [&] {
            auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
            if (!box)
                return;
            prompted = true;
            if (mode == "replace" && box->button(QMessageBox::Save))
                box->button(QMessageBox::Save)->click();
            else
                box->reject();
        });
        answer.start(0);
        for (auto *action : window.findChildren<QAction *>()) {
            if (action->shortcut() == QKeySequence("Ctrl+Alt+S")) {
                action->trigger();
                break;
            }
        }
        answer.stop();
        if (mode == "deleted") {
            QVERIFY(!QFile::exists(path));
        } else {
            QFile file(path);
            QVERIFY(file.open(QIODevice::ReadOnly));
            QCOMPARE(file.readAll(), mode == "replace" ? QByteArray("draftold")
                : mode == "preserved-time" ? QByteArray("new") : QByteArray("external"));
        }
        QVERIFY(prompted);
        QCOMPARE(buffer->isModified(), mode != "replace");
        QVERIFY(window.close());
    }

    void deletedFileKeepsItsText_data()
    {
        QTest::addColumn<bool>("cancelledSave");
        QTest::newRow("keep") << false;
        QTest::newRow("cancelled-save") << true;
    }

    void deletedFileKeepsItsText()
    {
        QFETCH(bool, cancelledSave);
        QTemporaryDir root;
        dataDir(root);
        const QString path = root.filePath("note.txt");
        write(path, "only copy");
        {
            EditorWindow window;
            window.openFiles({path});
            window.show();
            auto *buffer = window.findChild<Buffer *>();
            QVERIFY(buffer);
            QVERIFY(QFile::remove(path));
            // Showing the tab again looks at the disk.
            window.openFiles({path});
            if (cancelledSave)
                QVERIFY(answer("Cancel", [&] { clickNotice(window, "Save"); }));
            else
                clickNotice(window, "Keep");
            QVERIFY(buffer->isModified());
            QVERIFY(!QFile::exists(path));
            QVERIFY(answer("Cancel", [&] { trigger(window, QKeySequence("Ctrl+W")); }));
            QCOMPARE(window.findChildren<Buffer *>().size(), 1);
            QVERIFY(window.close());
        }
        EditorWindow next;
        QVERIFY(next.restoreSession());
        auto *buffer = next.findChild<Buffer *>();
        QVERIFY(buffer);
        QCOMPARE(buffer->path(), path);
        QCOMPARE(buffer->text(), QString("only copy"));
        QVERIFY(buffer->isModified());
        write(path, "recreated");
        const auto saveAll = [&] { trigger(next, QKeySequence("Ctrl+Alt+S")); };
        QVERIFY(answer("Cancel", saveAll));
        QCOMPARE(read(path), QByteArray("recreated"));
        QCOMPARE(buffer->text(), QString("only copy"));
        QVERIFY(buffer->isModified());
        QVERIFY(answer("Replace", saveAll));
        QCOMPARE(read(path), QByteArray("only copy"));
        QVERIFY(!buffer->isModified());
        QVERIFY(next.close());
    }

    void missingInactiveTabSurvivesClose()
    {
        QTemporaryDir root;
        const auto session = dataDir(root) + "/session.json";
        const auto path = root.filePath("note.txt");
        write(path, "only copy");
        {
            EditorWindow window;
            window.openFiles({path});
            window.newUntitled();
            window.show();
            QTRY_VERIFY_WITH_TIMEOUT(QFileInfo(session).isFile(), 3500);
            QVERIFY(QFile::remove(path));
            QVERIFY(window.close());
        }
        EditorWindow next;
        QVERIFY(next.restoreSession());
        for (auto *buffer : next.findChildren<Buffer *>()) {
            if (buffer->path() == path) {
                QVERIFY(buffer->isModified());
                QCOMPARE(buffer->text(), QString("only copy"));
                return;
            }
        }
        QFAIL("Missing inactive document was discarded");
    }

    void saveAsRefusesFilesOfOtherTabs_data()
    {
        QTest::addColumn<QString>("target");
        QTest::addColumn<bool>("deleted");
        QTest::newRow("same-path") << "files/open.txt" << false;
        QTest::newRow("file-alias") << "alias.txt" << false;
        QTest::newRow("directory-alias") << "linked/open.txt" << false;
        QTest::newRow("deleted-file-alias") << "alias.txt" << true;
    }

    void saveAsRefusesFilesOfOtherTabs()
    {
        QFETCH(QString, target);
        QFETCH(bool, deleted);
        QTemporaryDir root;
        dataDir(root);
        const QString path = root.filePath("files/open.txt");
        write(path, "open");
        QVERIFY(QFile::link(path, root.filePath("alias.txt")));
        QVERIFY(QFile::link(root.filePath("files"), root.filePath("linked")));
        EditorWindow window;
        window.openFiles({path});
        window.newUntitled();
        window.show();
        Buffer *draft = nullptr;
        for (auto *buffer : window.findChildren<Buffer *>()) {
            if (buffer->path().isEmpty())
                draft = buffer;
        }
        QVERIFY(draft);
        QTextCursor(draft->document()).insertText("draft");
        if (deleted)
            QVERIFY(QFile::remove(path));
        bool chosen = false, refused = false;
        QTimer drive;
        connect(&drive, &QTimer::timeout, &window, [&] {
            auto *modal = QApplication::activeModalWidget();
            if (auto *dialog = qobject_cast<QFileDialog *>(modal)) {
                if (chosen) {
                    dialog->reject();
                    return;
                }
                auto *name = dialog->findChild<QLineEdit *>("fileNameEdit");
                if (!name) {
                    dialog->reject();
                    return;
                }
                chosen = true;
                // selectFile() can leave the suggested name in a focused editor.
                name->setText(root.filePath(target));
                // Queued: the overwrite question must not nest in this slot.
                QMetaObject::invokeMethod(dialog, "accept", Qt::QueuedConnection);
            } else if (auto *box = qobject_cast<QMessageBox *>(modal)) {
                if (auto *yes = box->button(QMessageBox::Yes)) {
                    yes->click();
                    return;
                }
                refused = box->text().contains("open in another tab");
                box->reject();
            }
        });
        drive.start(20);
        trigger(window, QKeySequence("Ctrl+Shift+S"));
        drive.stop();
        QVERIFY(chosen);
        QVERIFY(refused);
        QVERIFY(draft->path().isEmpty());
        QVERIFY(draft->isModified());
        QCOMPARE(QFile::exists(path), !deleted);
        if (!deleted)
            QCOMPARE(read(path), QByteArray("open"));
        QVERIFY(window.close());
    }

    void openingAFileKeepsUndoneDraft()
    {
        QTemporaryDir root;
        dataDir(root);
        const QString path = root.filePath("note.txt");
        write(path, "saved");
        EditorWindow window;
        window.newUntitled();
        window.show();
        QPointer<Buffer> draft = window.findChild<Buffer *>();
        QVERIFY(draft);
        QTextCursor(draft->document()).insertText("draft");
        QVERIFY(draft->undo() >= 0);
        QVERIFY(draft->text().isEmpty());
        window.openFiles({path});
        // A closed tab deletes its buffer later.
        QCoreApplication::sendPostedEvents(nullptr, QEvent::DeferredDelete);
        QVERIFY(draft);
        QVERIFY(draft->redo() >= 0);
        QCOMPARE(draft->text(), QString("draft"));
        QVERIFY(window.close());
    }

    void replaceAllKeepsSelectionAndOtherTabs_data()
    {
        QTest::addColumn<int>("length");
        QTest::addColumn<QString>("selected");
        QTest::addColumn<QString>("typed");
        QTest::newRow("before-match") << 5 << "keep " << "xbar bar";
        QTest::newRow("with-match") << 8 << "keep bar" << "x bar";
    }

    void replaceAllKeepsSelectionAndOtherTabs()
    {
        QFETCH(int, length);
        QFETCH(QString, selected);
        QFETCH(QString, typed);
        QTemporaryDir root;
        dataDir(root);
        EditorWindow window;
        window.newUntitled();
        window.show();
        auto *other = window.findChild<Buffer *>();
        QVERIFY(other);
        QTextCursor(other->document()).insertText("foo");
        window.newUntitled();
        CodeEditor *editor = nullptr;
        for (auto *candidate : window.findChildren<CodeEditor *>()) {
            if (candidate->buffer() != other)
                editor = candidate;
        }
        QVERIFY(editor);
        Buffer *buffer = editor->buffer();
        const QString original = QStringLiteral("keep foo foo");
        QTextCursor(buffer->document()).insertText(original);
        QTextCursor cursor(buffer->document());
        cursor.setPosition(length, QTextCursor::KeepAnchor);
        editor->setTextCursor(cursor);
        trigger(window, QKeySequence("Ctrl+H"));
        for (auto *field : window.findChildren<QLineEdit *>()) {
            if (field->placeholderText() == "Find")
                field->setText("foo");
            else if (field->placeholderText() == "Replace with")
                field->setText("bar");
        }
        clickNotice(window, "Replace all");
        QCOMPARE(buffer->text(), QString("keep bar bar"));
        QCOMPARE(editor->textCursor().selectedText(), selected);
        QTest::keyClicks(editor, "x");
        QCOMPARE(buffer->text(), typed);
        editor->undo();
        editor->undo();
        QCOMPARE(buffer->text(), original);
        editor->redo();
        QCOMPARE(buffer->text(), QString("keep bar bar"));
        QCOMPARE(other->text(), QString("foo"));
        QVERIFY(window.close());
    }

    void cancelledCloseResumesAutosave()
    {
        QTemporaryDir root;
        const QString session = dataDir(root) + "/session.json";
        QVERIFY(QDir().mkpath(session));
        EditorWindow window;
        window.newUntitled();
        window.show();
        auto *buffer = window.findChild<Buffer *>();
        QVERIFY(buffer);
        QTextCursor(buffer->document()).insertText("draft");
        bool closed = true;
        QVERIFY(answer("Cancel", [&] { closed = window.close(); }));
        QVERIFY(!closed);
        QVERIFY(QDir().rmdir(session));
        // No further edit: the timer alone writes the session.
        QTRY_VERIFY_WITH_TIMEOUT(QFileInfo(session).isFile(), 3500);
        QVERIFY(window.close());
    }

    void quitWithoutBackupNeedsSavedDocuments_data()
    {
        QTest::addColumn<QString>("state");
        for (const char *name : {"saved", "modified", "untitled", "deleted"})
            QTest::newRow(name) << QString::fromLatin1(name);
    }

    void quitWithoutBackupNeedsSavedDocuments()
    {
        QFETCH(QString, state);
        QTemporaryDir root;
        const QString session = dataDir(root) + "/session.json";
        QVERIFY(QDir().mkpath(session));
        const QString path = root.filePath("note.txt");
        write(path, "saved");
        EditorWindow window;
        window.openFiles({path});
        window.show();
        auto *buffer = window.findChild<Buffer *>();
        QVERIFY(buffer);
        if (state == "modified")
            QTextCursor(buffer->document()).insertText("draft");
        // An empty new tab holds nothing to lose; a typed one does.
        window.newUntitled();
        if (state == "untitled") {
            for (auto *other : window.findChildren<Buffer *>()) {
                if (other != buffer)
                    QTextCursor(other->document()).insertText("draft");
            }
        }
        if (state == "deleted")
            QVERIFY(QFile::remove(path));
        bool closed = false;
        const bool offered = answer("Quit without backup", [&] { closed = window.close(); });
        QCOMPARE(offered, state == "saved");
        QCOMPARE(closed, state == "saved");
        QCOMPARE(window.isVisible(), state != "saved");
        if (!closed) {
            QVERIFY(QDir().rmdir(session));
            QVERIFY(window.close());
        }
    }

    void legacyUnsavedTabsSurvivePublicIdentity()
    {
        QTemporaryDir root;
        const QString data = dataDir(root);
        Buffer original("recovered");
        QTextCursor(original.document()).insertText("Unsaved before migration");
        QVERIFY(original.writeCache(data + "/buffers/recovered"));
        write(data + "/session.json", QJsonDocument(QJsonObject{
            {"version",1},{"clean",false},{"current",0},
            {"tabs",QJsonArray{QJsonObject{{"id","recovered"},{"path",""}}}}}).toJson());
        EditorWindow window;
        QVERIFY(window.restoreSession());
        const auto buffers = window.findChildren<Buffer *>();
        QCOMPARE(buffers.size(), 1);
        QCOMPARE(buffers.first()->text(), QStringLiteral("Unsaved before migration"));
        QVERIFY(buffers.first()->canUndo());
        QVERIFY(buffers.first()->isModified());
        window.close();
    }
    void corruptMetadataDoesNotPurgeRecovery()
    {
        QTemporaryDir root;
        const QString data = dataDir(root);
        const QString orphan = data + "/buffers/orphan/keep-text";
        write(orphan, "unreferenced recovery");
        write(data + "/session.json", "{broken");
        {
            EditorWindow window;
            QVERIFY(!window.restoreSession());
            QVERIFY(QFile::exists(orphan));
            QVERIFY(!QDir(data).entryList({"session.invalid-*.json"},QDir::Files).isEmpty());
            window.newUntitled();
            window.close();
        }
        EditorWindow reopened;
        QVERIFY(reopened.restoreSession());
        QVERIFY(QFile::exists(orphan));
        reopened.close();
    }
    void encodingChoiceCancelsOrPreservesUnicode()
    {
        QTemporaryDir root;
        dataDir(root);
        const QString path = root.filePath("latin1.txt");
        const QByteArray original("caf\xe9\n");
        write(path,original);
        EditorWindow window;
        window.openFiles({path});
        window.show();
        auto *buffer=window.findChild<Buffer *>();
        QVERIFY(buffer);
        QTextCursor cursor(buffer->document());
        cursor.movePosition(QTextCursor::End);
        cursor.insertText(QString::fromUtf8("Привет"));
        QAction *save=nullptr;
        for (auto *action:window.findChildren<QAction *>()) {
            if (action->shortcut()==QKeySequence::Save) save=action;
        }
        QVERIFY(save);
        const auto choose=[&](QMessageBox::StandardButton choice) {
            bool seen=false;
            QTimer timer;
            timer.setSingleShot(true);
            connect(&timer,&QTimer::timeout,&window,[&] {
                auto *box=qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
                if (!box) {
                    if (auto *modal=QApplication::activeModalWidget()) modal->close();
                    return;
                }
                auto *button=box->button(choice);
                if (!button) { box->reject(); return; }
                seen=true;
                button->click();
            });
            timer.start(0);
            save->trigger();
            timer.stop();
            return seen;
        };
        QVERIFY(choose(QMessageBox::Cancel));
        QFile file(path);
        QVERIFY(file.open(QIODevice::ReadOnly));
        QCOMPARE(file.readAll(),original);
        file.close();
        QVERIFY(buffer->isModified());
        QVERIFY(choose(QMessageBox::Yes));
        QVERIFY(file.open(QIODevice::ReadOnly));
        QCOMPARE(QString::fromUtf8(file.readAll()),QString::fromUtf8("café\nПривет"));
        QCOMPARE(buffer->encoding(),QStringLiteral("UTF-8"));
        QVERIFY(!buffer->isModified());
        window.close();
    }
    void failedHandoffNeverStartsAnotherWriter_data()
    {
        QTest::addColumn<bool>("busOwner");
        QTest::newRow("name-without-object") << true;
        QTest::newRow("locked-state-without-bus") << false;
    }

    void failedHandoffNeverStartsAnotherWriter()
    {
        QFETCH(bool, busOwner);
        QTemporaryDir root;
        const QString data = dataDir(root);
        QVERIFY(QDir().mkpath(data));
        auto bus = QDBusConnection::sessionBus();
        const QString service = "org.openkaryon.Editor";
        QLockFile lock(data + "/session.lock");
        QProcess child;
        if (busOwner) {
            QVERIFY(bus.registerService(service));
        } else {
            QVERIFY(lock.tryLock());
            auto env = QProcessEnvironment::systemEnvironment();
            env.insert("DBUS_SESSION_BUS_ADDRESS", "unix:path=" + root.filePath("missing"));
            child.setProcessEnvironment(env);
        }
        auto release = qScopeGuard([&] {
            if (busOwner)
                bus.unregisterService(service);
            if (child.state() != QProcess::NotRunning) {
                child.kill();
                child.waitForFinished();
            }
        });
        child.start(QString::fromUtf8(KARYO_EDITOR_EXECUTABLE), QStringList{});
        QVERIFY(child.waitForStarted(2000));
        QTRY_COMPARE_WITH_TIMEOUT(child.state(), QProcess::NotRunning, 3500);
        QCOMPARE(child.exitStatus(), QProcess::NormalExit);
        QVERIFY(child.exitCode() != 0);
        QVERIFY(!QFile::exists(data + "/session.json"));
    }

    void secondProcessUsesExistingWindow()
    {
        QTemporaryDir root;
        dataDir(root);
        const QString file = root.filePath("shared notes.txt");
        write(file,"shared document");
        EditorWindow window;
        window.openFiles({file});
        EditorService service(&window);
        auto bus=QDBusConnection::sessionBus();
        QVERIFY(bus.registerService("org.openkaryon.Editor"));
        QVERIFY(bus.registerObject("/org/openkaryon/Editor",&service,QDBusConnection::ExportScriptableSlots));
        QProcess child;
        child.start(QString::fromUtf8(KARYO_EDITOR_EXECUTABLE),{file});
        QVERIFY(child.waitForStarted(2000));
        QTRY_COMPARE_WITH_TIMEOUT(child.state(),QProcess::NotRunning,5000);
        QCOMPARE(child.exitStatus(),QProcess::NormalExit);
        QCOMPARE(child.exitCode(),0);
        QCOMPARE(window.findChildren<Buffer *>().size(),1);
        bus.unregisterObject("/org/openkaryon/Editor");
        bus.unregisterService("org.openkaryon.Editor");
        window.close();
    }
};
int main(int argc,char **argv)
{
    QTemporaryDir config;
    if (!config.isValid()) return 1;
    qputenv("XDG_CONFIG_HOME",config.path().toUtf8());
    QApplication app(argc,argv);
    app.setApplicationName("karyo-editor");
    app.setOrganizationName("openkaryon");
    WindowTest test;
    return QTest::qExec(&test,argc,argv);
}
#include "windowtest.moc"
