// SPDX-License-Identifier: GPL-3.0-or-later
#include "fileops.h"
#include <QApplication>
#include <QClipboard>
#include <QDir>
#include <QFile>
#include <QSaveFile>
#include <atomic>
#include <QMimeData>
#include <QScopeGuard>
#include <QSignalSpy>
#include <QTemporaryDir>
#include <QtTest>
#include <filesystem>
#include <sys/stat.h>
#include <unistd.h>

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
    static bool setMode(const QString &path, mode_t mode) {
        return ::chmod(QFile::encodeName(path).constData(), mode) == 0;
    }
    static int modeOf(const QString &path) {
        struct stat st{};
        return ::lstat(QFile::encodeName(path).constData(), &st) == 0 ? int(st.st_mode & 0777) : -1;
    }
    static QByteArray contents(const QString &path) {
        QFile file(path);
        return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
    }
    static QStringList names(const QString &dir) {
        return QDir(dir).entryList(QDir::AllEntries | QDir::Hidden | QDir::System | QDir::NoDotAndDotDot, QDir::Name);
    }
    // Let QTemporaryDir remove read-only test directories.
    static void unlock(const QString &dir) {
        if (dir.isEmpty())
            return;
        setMode(dir, 0700);
        const auto children = QDir(dir).entryList(QDir::Dirs | QDir::Hidden | QDir::NoSymLinks | QDir::NoDotAndDotDot);
        for (const QString &child : children)
            unlock(dir + "/" + child);
    }
    static bool separateVolumes(const QTemporaryDir &a, const QTemporaryDir &b) {
        struct stat left{}, right{};
        return a.isValid() && b.isValid() && ::stat(QFile::encodeName(a.path()).constData(), &left) == 0
            && ::stat(QFile::encodeName(b.path()).constData(), &right) == 0 && left.st_dev != right.st_dev;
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
    void copyReadOnlyTree()
    {
        if (::geteuid() == 0)
            QSKIP("Needs an unprivileged user");
        QTemporaryDir dir;
        const auto cleanup = qScopeGuard([&] { unlock(dir.path()); });
        const QString source = dir.filePath("source"), dest = dir.filePath("dest");
        QVERIFY(QDir().mkpath(source + "/nested")); QVERIFY(QDir().mkpath(dest));
        put(source + "/top"); put(source + "/nested/x", "nested");
        QVERIFY(setMode(source + "/nested", 0555)); QVERIFY(setMode(source, 0555));
        const QStringList copies{"source", "source (2)"};
        for (const QString &name : copies) {
            const QStringList errors = run(FileJob::Kind::Copy, {source}, dest);
            QVERIFY2(errors.isEmpty(), qPrintable(errors.join('\n')));
            const QString copy = dest + "/" + name;
            QCOMPARE(modeOf(copy), 0555);
            QCOMPARE(modeOf(copy + "/nested"), 0555);
            QCOMPARE(contents(copy + "/top"), QByteArray("data"));
            QCOMPARE(contents(copy + "/nested/x"), QByteArray("nested"));
        }
        QCOMPARE(names(dest), copies); // Neither overwritten nor left with staging debris.
    }
    void failedReadOnlyCopyLeavesNoStaging()
    {
        if (::geteuid() == 0)
            QSKIP("Needs an unprivileged user");
        QTemporaryDir dir;
        const auto cleanup = qScopeGuard([&] { unlock(dir.path()); });
        const QString source = dir.filePath("source"), dest = dir.filePath("dest");
        QVERIFY(QDir().mkpath(dest));
        // Siblings on both sides make a completed directory likely before the failure.
        for (const char *name : {"/a", "/b", "/y", "/z"}) {
            QVERIFY(QDir().mkpath(source + name));
            put(source + name + "/x");
            QVERIFY(setMode(source + name, 0555));
        }
        QCOMPARE(::mkfifo(QFile::encodeName(source + "/pipe").constData(), 0600), 0);
        QCOMPARE(run(FileJob::Kind::Copy, {source}, dest).size(), 1);
        QVERIFY(names(dest).isEmpty());
        QCOMPARE(contents(source + "/a/x"), QByteArray("data"));
    }
    void failedPublicationEmptiesStaging()
    {
        if (::geteuid() == 0)
            QSKIP("Needs an unprivileged user");
        QTemporaryDir dir;
        const auto cleanup = qScopeGuard([&] { unlock(dir.path()); });
        const QString source = dir.filePath("source"), dest = dir.filePath("dest");
        QVERIFY(QDir().mkpath(source + "/nested")); QVERIFY(QDir().mkpath(dest));
        put(source + "/nested/x");
        QVERIFY(setMode(source + "/nested", 0555)); QVERIFY(setMode(source, 0555));
        auto *job = FileJob::start(FileJob::Kind::Copy, {source}, dest);
        QSignalSpy finished(job, &FileJob::finished);
        connect(job, &FileJob::progress, job, [&] { setMode(dest, 0555); }, Qt::DirectConnection);
        QVERIFY(finished.wait(15000));
        // The locked destination prevents removing the staging directory itself,
        // which must be reported. Its read-only contents must still be removed.
        const QStringList errors = finished.first().first().toStringList();
        const QStringList left = names(dest);
        QCOMPARE(left.size(), 1);
        QVERIFY(left.first().startsWith(".karyo-copy-"));
        QVERIFY(names(dest + "/" + left.first()).isEmpty());
        QCOMPARE(errors.size(), 2);
        QVERIFY(errors.last().contains(dest + "/" + left.first()));
        QCOMPARE(contents(source + "/nested/x"), QByteArray("data"));
    }
    void crossVolumeMoveOfLockedTree_data()
    {
        QTest::addColumn<QString>("locked");
        QTest::newRow("root") << QString();
        QTest::newRow("nested") << QString("/locked");
    }
    void crossVolumeMoveOfLockedTree()
    {
        if (::geteuid() == 0)
            QSKIP("Needs an unprivileged user");
        QFETCH(QString, locked);
        QTemporaryDir from("/tmp/file-job-XXXXXX"), to("/dev/shm/file-job-XXXXXX");
        if (!separateVolumes(from, to))
            QSKIP("Needs two writable filesystems");
        const auto cleanup = qScopeGuard([&] { unlock(from.path()); unlock(to.path()); });
        const QString source = from.filePath("entry"), target = to.filePath("entry");
        const QString file = locked + "/sub/x";
        QVERIFY(QDir().mkpath(source + locked + "/sub"));
        put(source + file); put(source + "/other", "other");
        QVERIFY(setMode(source + locked, 0555));

        const QStringList errors = run(FileJob::Kind::Move, {source}, to.path());
        QCOMPARE(errors.size(), 1);
        QVERIFY2(errors.first().contains("The complete copy is at " + target + "."), qPrintable(errors.first()));
        QVERIFY2(errors.first().contains("Nothing was deleted"), qPrintable(errors.first()));
        QVERIFY2(errors.first().contains(source), qPrintable(errors.first()));
        for (const QString &root : {source, target}) {
            QCOMPARE(contents(root + file), QByteArray("data"));
            QCOMPARE(contents(root + "/other"), QByteArray("other"));
            QCOMPARE(modeOf(root + locked), 0555);
        }
        QCOMPARE(names(from.path()), QStringList{"entry"});
        QCOMPARE(names(to.path()), QStringList{"entry"});
    }
    void crossVolumeMoveWithEmptyReadOnlyDirectory()
    {
        if (::geteuid() == 0)
            QSKIP("Needs an unprivileged user");
        QTemporaryDir from("/tmp/file-job-XXXXXX"), to("/dev/shm/file-job-XXXXXX");
        if (!separateVolumes(from, to))
            QSKIP("Needs two writable filesystems");
        const auto cleanup = qScopeGuard([&] { unlock(from.path()); unlock(to.path()); });
        QVERIFY(QDir().mkpath(from.filePath("entry/empty")));
        put(from.filePath("entry/file"));
        QVERIFY(setMode(from.filePath("entry/empty"), 0555));
        const QStringList errors = run(FileJob::Kind::Move, {from.filePath("entry")}, to.path());
        QVERIFY2(errors.isEmpty(), qPrintable(errors.join('\n')));
        QVERIFY(names(from.path()).isEmpty());
        QCOMPARE(names(to.path()), QStringList{"entry"});
        QCOMPARE(modeOf(to.filePath("entry/empty")), 0555);
        QCOMPARE(contents(to.filePath("entry/file")), QByteArray("data"));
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
