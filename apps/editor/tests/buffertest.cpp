// SPDX-License-Identifier: GPL-3.0-or-later
// Checks the buffer's own undo history and its cache: what a crash leaves
// behind comes back, and Ctrl+Z still walks through the edits.
//
//   karyo-editor-buffertest                      run the checks
//   karyo-editor-buffertest --crash DATA FILE    also leave a crashed
//       session in DATA (the editor's data folder) with unsaved edits to FILE
#include "buffer.h"

#include <QDir>
#include <QFileInfo>
#include <QFile>
#include <QGuiApplication>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QTemporaryDir>
#include <QTextCursor>
#include <QTextDocument>

#include <cstdio>

namespace {

int failures = 0;

void check(bool ok, const char *what)
{
    if (!ok) {
        std::fprintf(stderr, "FAIL: %s\n", what);
        ++failures;
    }
}

void writeFile(const QString &path, const QByteArray &bytes)
{
    QFile file(path);
    file.open(QIODevice::WriteOnly);
    file.write(bytes);
}

QByteArray readFile(const QString &path)
{
    QFile file(path);
    file.open(QIODevice::ReadOnly);
    return file.readAll();
}

// Types text one character at a time, as keystrokes arrive.
void type(Buffer &buffer, const QString &text)
{
    QTextCursor cursor(buffer.document());
    cursor.movePosition(QTextCursor::End);
    for (const QChar c : text)
        cursor.insertText(QString(c));
}

} // namespace

int main(int argc, char **argv)
{
    if (qEnvironmentVariableIsEmpty("QT_QPA_PLATFORM"))
        qputenv("QT_QPA_PLATFORM", "offscreen");
    QGuiApplication app(argc, argv);
    QTemporaryDir temp;
    const QString file = temp.filePath(QStringLiteral("Snakefile"));
    writeFile(file, "rule all:\n");

    {
        Buffer buffer(QStringLiteral("a"));
        QString error;
        check(buffer.load(file, &error), "load");
        check(!buffer.isModified() && !buffer.canUndo(), "a loaded file is unmodified");
        type(buffer, QStringLiteral("    input:"));
        buffer.breakTyping();
        QTextCursor cursor(buffer.document());
        cursor.movePosition(QTextCursor::End);
        cursor.insertText(QStringLiteral("\n        \"x\""));
        check(buffer.text() == QStringLiteral("rule all:\n    input:\n        \"x\""), "typed text");
        check(buffer.isModified(), "typing modifies");

        const QString cache = temp.filePath(QStringLiteral("cache-a"));
        check(buffer.writeCache(cache), "write cache");

        // What the next start finds after a crash.
        Buffer restored(QStringLiteral("a"));
        check(restored.readCache(cache, file, &error), "read cache");
        check(restored.text() == buffer.text(), "unsaved text restored");
        check(restored.isModified(), "restored text is unsaved");
        check(restored.undo() >= 0 && restored.text() == QStringLiteral("rule all:\n    input:"),
              "first undo takes the pasted line");
        // "    input:" was typed key by key: a step per word, the indentation first.
        check(restored.undo() >= 0 && restored.text() == QStringLiteral("rule all:\n    "), "undo takes a typed word");
        check(restored.undo() >= 0 && restored.text() == QStringLiteral("rule all:\n"), "undo takes the indentation");
        check(!restored.isModified(), "undone to the saved text");
        check(restored.redo() >= 0 && restored.redo() >= 0 && restored.redo() >= 0 && restored.text() == buffer.text(),
              "redo after restore");

        // Revert is a step too.
        check(restored.load(file, &error) && restored.text() == QStringLiteral("rule all:\n"), "revert");
        check(!restored.isModified(), "reverted is saved");
        check(restored.undo() >= 0 && restored.text() == buffer.text(), "undo brings back what revert dropped");

        // Replace all is one step.
        restored.beginGroup();
        QTextCursor edit(restored.document());
        edit = restored.document()->find(QStringLiteral("input"));
        edit.insertText(QStringLiteral("output"));
        edit = restored.document()->find(QStringLiteral("rule"));
        edit.insertText(QStringLiteral("checkpoint"));
        restored.endGroup();
        check(restored.text().startsWith(QStringLiteral("checkpoint all:\n    output:")), "grouped edits");
        check(restored.undo() >= 0 && restored.text() == buffer.text(), "one undo for a group");

        // Saving writes the text, and the history stays.
        check(restored.save(file, &error) && !restored.isModified(), "save");
        check(restored.canUndo(), "history kept after save");
    }

    {
        // A file changed while the editor was closed: the old history no
        // longer fits it and is dropped.
        Buffer buffer(QStringLiteral("b"));
        QString error;
        buffer.load(file, &error);
        type(buffer, QStringLiteral("# note"));
        buffer.save(file, &error);
        const QString cache = temp.filePath(QStringLiteral("cache-b"));
        buffer.writeCache(cache);
        writeFile(file, "rule other:\n");
        Buffer restored(QStringLiteral("b"));
        check(restored.readCache(cache, file, &error), "read cache of a changed file");
        check(restored.text() == QStringLiteral("rule other:\n") && !restored.canUndo(), "stale history dropped");
    }

    {
        const QString latinPath = temp.filePath(QStringLiteral("legacy-latin1.txt"));
        const QByteArray original("caf\xe9\n");
        writeFile(latinPath, original);
        Buffer buffer(QStringLiteral("latin1"));
        QString error;
        check(buffer.load(latinPath, &error), "load Latin-1 text");
        type(buffer, QString::fromUtf8("Привет"));
        check(!buffer.save(latinPath, &error), "refuse lossy Latin-1 save");
        QFile preserved(latinPath);
        preserved.open(QIODevice::ReadOnly);
        check(preserved.readAll() == original, "lossy save preserves original bytes");
        preserved.close();
        check(buffer.isModified(), "lossy save keeps unsaved state");
        check(buffer.needsUtf8(), "report encoding conversion needed");
        buffer.useUtf8();
        check(buffer.save(latinPath, &error), "save explicitly as UTF-8");
        check(buffer.encoding() == QLatin1String("UTF-8"), "conversion updates encoding");
        check(!buffer.isModified(), "successful conversion marks saved");
        QFile converted(latinPath);
        converted.open(QIODevice::ReadOnly);
        check(QString::fromUtf8(converted.readAll()) == QString::fromUtf8("café\nПривет"),
              "UTF-8 preserves old and new characters");
    }

    {
        const QString path = temp.filePath("concurrent.txt");
        const QString cache = temp.filePath("concurrent-cache");
        writeFile(path, "before");
        QString error;
        Buffer draft("draft");
        check(draft.load(path, &error), "load concurrent text");
        type(draft, " edits");
        check(draft.writeCache(cache), "write recovery baseline");
        writeFile(path, "external");
        Buffer recovered("draft");
        check(recovered.readCache(cache, path, &error), "restore concurrent draft");
        check(!recovered.save(path, &error), "no implicit replacement on recovery");
        check(!recovered.save(path, &error, [&] {
            writeFile(path, "later revision");
            return true;
        }), "stale confirmation cannot overwrite a later save");
        QFile result(path);
        check(result.open(QIODevice::ReadOnly) && result.readAll() == "later revision",
              "latest external text preserved");
        check(recovered.isModified(), "conflicted draft remains dirty");
    }

    {
        // A UTF-8 sequence cut off by the end of the file means Latin-1.
        const QString path = temp.filePath("cut-off.txt");
        for (const QByteArray &bytes : {QByteArray("caf\xe9"), QByteArray("\xe9"), QByteArray("\xef\xbb"),
                                        QByteArray("text \xf0\x9f\x98"), QByteArray("\xe9t\xe9")}) {
            writeFile(path, bytes);
            Buffer buffer("cut-off");
            QString error;
            check(buffer.load(path, &error) && buffer.text() == QString::fromLatin1(bytes), "cut-off bytes loaded");
            check(buffer.encoding() == QLatin1String("ISO-8859-1"), "cut-off sequence is not UTF-8");
            type(buffer, "x");
            check(buffer.save(path, &error) && readFile(path) == bytes + 'x', "cut-off bytes saved");
        }
        for (const QByteArray &bytes : {QByteArray("caf\xc3\xa9"), QByteArray("\xf0\x9f\x98\x80"), QByteArray("a"),
                                        QByteArray()}) {
            for (const QByteArray &bom : {QByteArray(), QByteArray("\xef\xbb\xbf")}) {
                writeFile(path, bom + bytes);
                Buffer buffer("complete");
                QString error;
                check(buffer.load(path, &error) && buffer.text() == QString::fromUtf8(bytes), "complete UTF-8 loaded");
                check(buffer.encoding() == QLatin1String("UTF-8"), "complete UTF-8 recognized");
                check(buffer.save(path, &error) && readFile(path) == bytes, "complete UTF-8 saved");
            }
        }
    }

    {
        // Keeping the text over a changed file: its old saved step is not on disk.
        const QString path = temp.filePath("kept.txt");
        const QString cache = temp.filePath("kept-cache");
        writeFile(path, "A");
        QString error;
        Buffer buffer("kept");
        check(buffer.load(path, &error), "load kept text");
        type(buffer, "x");
        writeFile(path, "external B");
        check(buffer.changedOnDisk(), "external change noticed");
        buffer.acceptDiskVersion();
        check(!buffer.changedOnDisk(), "kept text stops the report");
        check(buffer.undo() >= 0 && buffer.text() == "A", "undo to the text loaded first");
        check(buffer.isModified(), "text that differs from the disk is modified");
        check(buffer.writeCache(cache), "write kept text");
        Buffer restored("kept");
        check(restored.readCache(cache, path, &error) && restored.text() == "A" && restored.isModified(),
              "kept text restored");
        check(!restored.save(path, &error) && readFile(path) == "external B", "kept text still asks before replacing");
    }

    {
        // Only the time changed: the saved step is still on disk.
        const QString path = temp.filePath("touched.txt");
        writeFile(path, "A");
        QString error;
        Buffer buffer("touched");
        check(buffer.load(path, &error), "load touched text");
        type(buffer, "x");
        {
            QFile touched(path);
            check(touched.open(QIODevice::ReadWrite)
                  && touched.setFileTime(QDateTime::currentDateTime().addSecs(60), QFileDevice::FileModificationTime),
                  "touch the file");
        }
        check(buffer.changedOnDisk(), "touched file noticed");
        buffer.acceptDiskVersion();
        check(buffer.isModified() && buffer.undo() >= 0 && !buffer.isModified(), "undo to the text on disk is saved");
    }

    {
        // The same text in another format: the format on disk wins over the cache.
        const QString path = temp.filePath("format.txt");
        const QString cache = temp.filePath("format-cache");
        writeFile(path, "caf\xe9\n");
        QString error;
        Buffer buffer("format");
        check(buffer.load(path, &error), "load Latin-1 LF text");
        type(buffer, "x");
        check(buffer.save(path, &error) && buffer.writeCache(cache), "write clean Latin-1 cache");
        writeFile(path, "caf\xc3\xa9\r\nx");
        Buffer restored("format");
        check(restored.readCache(cache, path, &error) && !restored.isModified(), "restore converted file");
        check(restored.crlf() && restored.encoding() == QLatin1String("UTF-8"), "format on disk kept");
        check(restored.canUndo(), "history of the same text kept");
        type(restored, "y");
        check(restored.save(path, &error) && readFile(path) == "caf\xc3\xa9\r\nxy", "edit saved in the format on disk");
    }

    {
        // U+2028 and no-break spaces are text, not line endings or spaces.
        const QString path = temp.filePath("separators.txt");
        const QString cache = temp.filePath("separators-cache");
        for (const QByteArray &bytes : {QByteArray("one\xe2\x80\xa8two\xc2\xa0three\nlast\n"),
                                        QByteArray("one\xe2\x80\xa8two\xc2\xa0three\r\nlast\r\n")}) {
            writeFile(path, bytes);
            const QString text = QString::fromUtf8(bytes).replace("\r\n", "\n");
            QString error;
            Buffer buffer("separators");
            check(buffer.load(path, &error) && buffer.text() == text, "separators loaded");

            QTextCursor cursor(buffer.document());
            cursor.setPosition(2);
            cursor.setPosition(5, QTextCursor::KeepAnchor);
            cursor.removeSelectedText();
            check(buffer.text() == QString(text).remove(2, 3), "line separator removed");
            check(buffer.undo() >= 0 && buffer.text() == text, "undo restores the line separator");

            type(buffer, "x");
            check(buffer.writeCache(cache), "write separators cache");
            Buffer restored("separators");
            check(restored.readCache(cache, path, &error) && restored.text() == text + QLatin1Char('x'),
                  "separators recovered");
            check(restored.save(path, &error) && readFile(path) == bytes + 'x', "separators saved");
            check(restored.undo() >= 0 && restored.save(path, &error) && readFile(path) == bytes,
                  "undo after recovery saves the original bytes");
        }
    }

    {
        // A truncated cache is one complete input. Keep the replacement
        // character at the end so missing bytes are visible after recovery.
        const QString cache = temp.filePath("truncated-cache");
        check(QDir().mkpath(cache), "create truncated cache");
        writeFile(cache + "/text.txt", QByteArray("tail\xe2"));
        QString error;
        Buffer restored("truncated");
        check(restored.readCache(cache, QString(), &error)
                  && restored.text() == QStringLiteral("tail\ufffd"), "recover truncated UTF-8");
    }

    {
        // Pasted text can start with U+FEFF. Recovery keeps it, the history and CRLF.
        const QString path = temp.filePath("leading-feff.txt");
        const QString cache = temp.filePath("leading-feff-cache");
        const QByteArray bytes("a\r\nb\r\n");
        writeFile(path, bytes);
        QString error;
        Buffer buffer("leading-feff");
        check(buffer.load(path, &error), "load CRLF text");
        QTextCursor cursor(buffer.document());
        cursor.insertText(QChar(0xfeff) + QStringLiteral("new "));
        check(buffer.writeCache(cache), "write leading U+FEFF cache");
        Buffer restored("leading-feff");
        check(restored.readCache(cache, path, &error) && restored.text() == buffer.text(), "leading U+FEFF recovered");
        check(restored.crlf(), "CRLF recovered");
        check(restored.undo() >= 0 && !restored.isModified(), "history recovered");
        check(restored.save(path, &error) && readFile(path) == bytes, "recovered CRLF text saved");
    }

    if (argc == 4 && qstrcmp(argv[1], "--crash") == 0) {
        // A session as a crash leaves it: unsaved edits, "clean" false.
        const QString data = QString::fromLocal8Bit(argv[2]);
        const QString target = QString::fromLocal8Bit(argv[3]);
        Buffer buffer(QStringLiteral("crashed"));
        QString error;
        buffer.load(target, &error);
        QTextCursor cursor(buffer.document());
        cursor.movePosition(QTextCursor::Start);
        cursor.movePosition(QTextCursor::Down);
        cursor.insertText(QStringLiteral("SAMPLES_DONE = True  # typed before the crash\n"));
        buffer.writeCache(data + QStringLiteral("/buffers/crashed"));
        QJsonObject tab{{QStringLiteral("id"), QStringLiteral("crashed")},
                        {QStringLiteral("path"), QFileInfo(target).absoluteFilePath()},
                        {QStringLiteral("cursor"), 30}};
        QJsonObject session{{QStringLiteral("version"), 1},
                            {QStringLiteral("clean"), false},
                            {QStringLiteral("current"), 0},
                            {QStringLiteral("tabs"), QJsonArray{tab}}};
        QDir().mkpath(data);
        writeFile(data + QStringLiteral("/session.json"), QJsonDocument(session).toJson());
    }

    std::fprintf(stderr, failures ? "buffer test: %d failed\n" : "buffer test: ok\n", failures);
    return failures ? 1 : 0;
}
