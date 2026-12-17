// SPDX-License-Identifier: GPL-3.0-or-later
#include "fileops.h"
#include <QApplication>
#include <QClipboard>
#include <QDir>
#include <QFile>
#include <QSaveFile>
#include <atomic>
#include <QMimeData>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QtTest>
#include <filesystem>
#include <sys/stat.h>

class FileOperationsTest : public QObject {
    Q_OBJECT
    static void put(const QString &path, const QByteArray &value = "data") {
        QFile file(path);
        QVERIFY(file.open(QIODevice::WriteOnly));
        QCOMPARE(file.write(value), value.size());
    }
    static QStringList run(FileJob::Kind kind, const QStringList &paths, const QString &target = {}) {
        QSignalSpy finished(FileJob::start(kind, paths, target), &FileJob::finished);
        if (!finished.wait(15000)) {
            QTest::qFail("File job did not finish", __FILE__, __LINE__);
            return {"timeout"};
        }
        return finished.first().first().toStringList();
    }
private Q_SLOTS:
    void clipboardFormats() {
        FileClipboard::set({"/tmp/a b", "/tmp/other"}, true);
        bool cut = false;
        QCOMPARE(FileClipboard::paths(&cut), QStringList({"/tmp/a b", "/tmp/other"}));
        QVERIFY(cut);
        QVERIFY(FileClipboard::hasFiles());
        QCOMPARE(QApplication::clipboard()->mimeData()->data("application/x-kde-cutselection"), QByteArray("1"));
        auto *data = new QMimeData;
        data->setUrls({QUrl("https://example.invalid/file")});
        QApplication::clipboard()->setMimeData(data);
        QVERIFY(!FileClipboard::hasFiles());
        QApplication::clipboard()->clear();
        cut = true;
        QVERIFY(FileClipboard::paths(&cut).isEmpty());
        QVERIFY(!cut);
    }
    void copyCollisionAndLinks() {
        QTemporaryDir dir;
        const QString from = dir.filePath("source"), dest = dir.filePath("dest");
        QVERIFY(QDir().mkpath(from)); QVERIFY(QDir().mkpath(dest));
        put(from + "/part.tar.gz", "new"); put(dest + "/part.tar.gz", "old");
        QVERIFY(run(FileJob::Kind::Copy, {from + "/part.tar.gz"}, dest).isEmpty());
        QFile old(dest + "/part.tar.gz"); QVERIFY(old.open(QIODevice::ReadOnly)); QCOMPARE(old.readAll(), QByteArray("old"));
        QFile copy(dest + "/part (2).tar.gz"); QVERIFY(copy.open(QIODevice::ReadOnly)); QCOMPARE(copy.readAll(), QByteArray("new"));
        std::filesystem::create_symlink("missing", QFile::encodeName(dest + "/dangling").constData());
        QCOMPARE(FileJob::freeName(dest, "dangling"), QString("dangling (2)"));
        std::filesystem::create_symlink("part.tar.gz", QFile::encodeName(from + "/relative").constData());
        QVERIFY(run(FileJob::Kind::Copy, {from}, dest).isEmpty());
        QCOMPARE(std::filesystem::read_symlink(QFile::encodeName(dest + "/source/relative").constData()).string(), std::string("part.tar.gz"));
        QVERIFY(QFileInfo(dest + "/source/relative").exists());
    }
    void rejectDescendantAndFailedTree() {
        QTemporaryDir dir;
        const QString source = dir.filePath("source"), child = source + "/child", dest = dir.filePath("dest");
        QVERIFY(QDir().mkpath(child)); QVERIFY(QDir().mkpath(dest));
        put(source + "/keep");
        const QString alias = dir.filePath("alias");
        QVERIFY(QFile::link(child, alias));
        QVERIFY(!run(FileJob::Kind::Copy, {source}, alias).isEmpty());
        QVERIFY(!QFileInfo::exists(child + "/source"));
        const QByteArray fifo = QFile::encodeName(source + "/pipe");
        QCOMPARE(::mkfifo(fifo.constData(), 0600), 0);
        QVERIFY(!run(FileJob::Kind::Copy, {source}, dest).isEmpty());
        QVERIFY(!QFileInfo::exists(dest + "/source"));
        QVERIFY(QFileInfo::exists(source + "/keep"));
        QVERIFY(QDir(dest).entryList(QDir::AllEntries | QDir::Hidden | QDir::NoDotAndDotDot).isEmpty());
    }
    void crossVolumeMove_data()
    {
        QTest::addColumn<QString>("mutation");
        for (const char *name : {"none", "save", "append", "new-child", "replace-child", "tree"})
            QTest::newRow(name) << QString::fromLatin1(name);
    }

    void crossVolumeMove()
    {
        QFETCH(QString, mutation);
        QTemporaryDir from("/tmp/file-job-XXXXXX"), to("/dev/shm/file-job-XXXXXX");
        struct stat left{}, right{};
        if (!from.isValid() || !to.isValid()
            || ::stat(QFile::encodeName(from.path()), &left) || ::stat(QFile::encodeName(to.path()), &right)
            || left.st_dev == right.st_dev)
            QSKIP("Needs two writable filesystems");

        const bool tree = mutation.endsWith("child") || mutation == "tree";
        const QString root = from.filePath("entry");
        if (tree)
            QVERIFY(QDir().mkpath(root + "/nested"));
        const QString relative = tree ? "/nested/file" : "";
        const QString path = root + relative;
        const QByteArray original(8 * 1024 * 1024, 'A');
        put(path, original);
        std::atomic_bool mutated{false};
        auto *job = FileJob::start(FileJob::Kind::Move, {root}, to.path());
        QSignalSpy finished(job, &FileJob::finished);
        connect(job, &FileJob::progress, job, [&](qint64 done, qint64 total, const QString &) {
            if (mutated || done <= 0 || done >= total)
                return;
            if (mutation == "save" || mutation == "replace-child") {
                QSaveFile update(path);
                mutated = update.open(QIODevice::WriteOnly) && update.write("updated") == 7 && update.commit();
            } else if (mutation == "append" || mutation == "new-child") {
                QFile update(mutation == "append" ? path : root + "/new");
                mutated = update.open(QIODevice::Append) && update.write("more") == 4 && update.flush();
            }
        }, Qt::DirectConnection);
        QVERIFY(finished.wait(15000));
        const auto errors = finished.first().first().toStringList();
        if (mutation == "none" || mutation == "tree") {
            QVERIFY2(errors.isEmpty(), qPrintable(errors.join('\n')));
            QVERIFY(!QFileInfo::exists(root));
            QFile copy(to.filePath("entry") + relative);
            QVERIFY(copy.open(QIODevice::ReadOnly));
            QCOMPARE(copy.readAll(), original);
            return;
        }
        QVERIFY(mutated);
        QFile retained(mutation == "new-child" ? root + "/new" : path);
        QVERIFY(retained.open(QIODevice::ReadOnly));
        QCOMPARE(retained.readAll(), mutation == "append" ? original + "more"
            : mutation == "new-child" ? QByteArray("more") : QByteArray("updated"));
        QVERIFY(!errors.isEmpty());
    }
    void deletionReportsOnlySuccessfulEntries()
    {
        QTemporaryDir root;
        const QString file = root.filePath("file");
        put(file);
        auto *job = FileJob::start(FileJob::Kind::Delete, {file, root.filePath("missing")});
        QSignalSpy deleted(job, &FileJob::deleted);
        QSignalSpy finished(job, &FileJob::finished);
        QVERIFY(finished.wait(15000));
        QCOMPARE(deleted.size(), 1);
        QCOMPARE(deleted.first().first().toString(), file);
        QCOMPARE(finished.first().first().toStringList().size(), 1);
    }
    void movesAndDelete() {
        QTemporaryDir dir;
        const QString dest = dir.filePath("dest"); QVERIFY(QDir().mkpath(dest));
        const QString file = dir.filePath("original"); put(file);
        QVERIFY(run(FileJob::Kind::Move, {file}, dest).isEmpty());
        QVERIFY(!QFileInfo::exists(file)); QVERIFY(QFileInfo::exists(dest + "/original"));
        QVERIFY(run(FileJob::Kind::Move, {dest + "/original"}, dest).isEmpty());
        QVERIFY(!QFileInfo::exists(dest + "/original (2)"));
        QVERIFY(run(FileJob::Kind::Delete, {dest + "/original"}).isEmpty());
        QVERIFY(!QFileInfo::exists(dest + "/original"));
        QVERIFY(!run(FileJob::Kind::Copy, {file}, dir.filePath("missing")).isEmpty());
        QVERIFY(run(FileJob::Kind::Copy, {}, dest).isEmpty());
    }
};
QTEST_MAIN(FileOperationsTest)
#include "fileoperationstest.moc"
