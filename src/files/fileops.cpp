// SPDX-License-Identifier: GPL-3.0-or-later
#include "fileops.h"

#include <QApplication>
#include <QClipboard>
#include <QDir>
#include <QDirIterator>
#include <QFile>
#include <QFileInfo>
#include <QMimeData>
#include <QThread>
#include <QTemporaryDir>
#include <QTimer>
#include <cerrno>
#include <filesystem>
#include <fcntl.h>
#include <linux/fs.h>
#include <sys/syscall.h>
#include <sys/stat.h>
#include <unistd.h>

namespace FileClipboard {

void set(const QStringList &paths, bool cut)
{
    auto *data = new QMimeData;
    QList<QUrl> urls;
    QByteArray gnome = cut ? "cut" : "copy";
    for (const QString &path : paths) {
        const QUrl url = QUrl::fromLocalFile(path);
        urls.append(url);
        gnome += '\n' + url.toEncoded();
    }
    data->setUrls(urls);
    data->setText(paths.join(QLatin1Char('\n')));
    // Nautilus, Nemo and PCManFM read the cut flag from this format; Dolphin from the KDE one.
    data->setData(QStringLiteral("x-special/gnome-copied-files"), gnome);
    data->setData(QStringLiteral("application/x-kde-cutselection"), cut ? "1" : "0");
    QApplication::clipboard()->setMimeData(data);
}

QStringList paths(bool *cut)
{
    const QMimeData *data = QApplication::clipboard()->mimeData();
    QStringList result;
    if (cut)
        *cut = false;
    if (!data)
        return result;
    bool isCut = false;
    if (data->hasFormat(QStringLiteral("x-special/gnome-copied-files")))
        isCut = data->data(QStringLiteral("x-special/gnome-copied-files")).startsWith("cut");
    else if (data->hasFormat(QStringLiteral("application/x-kde-cutselection")))
        isCut = data->data(QStringLiteral("application/x-kde-cutselection")) == "1";
    for (const QUrl &url : data->urls()) {
        if (url.isLocalFile())
            result.append(url.toLocalFile());
    }
    if (cut)
        *cut = isCut;
    return result;
}

bool hasFiles()
{
    const QMimeData *data = QApplication::clipboard()->mimeData();
    return data && !paths().isEmpty();
}

} // namespace FileClipboard

FileJob::FileJob(Kind kind, const QStringList &sources, const QString &targetDir)
    : m_kind(kind)
    , m_sources(sources)
    , m_target(targetDir)
{
}

FileJob *FileJob::start(Kind kind, const QStringList &sources, const QString &targetDir)
{
    auto *job = new FileJob(kind, sources, targetDir);
    auto *thread = new QThread;
    job->moveToThread(thread);
    connect(thread, &QThread::started, job, &FileJob::run);
    connect(job, &FileJob::finished, thread, &QThread::quit);
    connect(thread, &QThread::finished, job, &QObject::deleteLater);
    connect(thread, &QThread::finished, thread, &QObject::deleteLater);
    // Give callers a chance to connect completion before even an empty job runs.
    QTimer::singleShot(0, thread, [thread] { thread->start(); });
    return job;
}

namespace {

bool occupied(const QString &path)
{
    const QFileInfo info(path);
    return info.exists() || info.isSymLink(); // A dangling link still owns its name.
}

// Linux native publication must not overwrite a concurrent copy or an empty directory.
// Missing kernel support is a reported failure, never an unsafe rename fallback.
bool publish(const QString &source, const QString &target)
{
    const QByteArray from = QFile::encodeName(source), to = QFile::encodeName(target);
    return ::syscall(SYS_renameat2, AT_FDCWD, from.constData(), AT_FDCWD,
                     to.constData(), RENAME_NOREPLACE) == 0;
}

} // namespace

QString FileJob::freeName(const QString &dir, const QString &name)
{
    if (name.isEmpty() || name == QLatin1String(".") || name == QLatin1String("..")
        || name.contains(QLatin1Char('/')))
        return {};
    const QDir target(dir);
    if (!occupied(target.filePath(name)))
        return name;
    // Keep compound suffixes together: reads.fastq.gz -> reads (2).fastq.gz.
    const qsizetype dot = name.indexOf(QLatin1Char('.'), 1);
    const QString base = dot > 0 ? name.left(dot) : name;
    const QString suffix = dot > 0 ? name.mid(dot) : QString();
    for (quint64 i = 2; i < 1'000'000; ++i) {
        const QString candidate = QStringLiteral("%1 (%2)%3").arg(base).arg(i).arg(suffix);
        if (!occupied(target.filePath(candidate)))
            return candidate;
    }
    return {}; // Never return the original occupied name on exhaustion.
}

// A fallback move spans two filesystems. Never remove whatever happens to
// occupy the original name after copying, or recursively erase a changed tree.
struct FileJob::MoveSnapshot
{
    struct Entry {
        QString suffix;
        struct stat before;

        bool matches(const struct stat &now, bool renamed = false) const
        {
            const auto same = [](timespec a, timespec b) {
                return a.tv_sec == b.tv_sec && a.tv_nsec == b.tv_nsec;
            };
            return before.st_dev == now.st_dev && before.st_ino == now.st_ino
                && before.st_mode == now.st_mode && before.st_size == now.st_size
                && same(before.st_mtim, now.st_mtim)
                && (renamed || same(before.st_ctim, now.st_ctim));
        }
    };
    QString source;
    QList<Entry> entries;

    bool record(const QString &path)
    {
        struct stat st{};
        if (::lstat(QFile::encodeName(path), &st) != 0
            || (!entries.isEmpty() && st.st_dev != entries.first().before.st_dev))
            return false;
        entries.append(Entry{path.mid(source.size()), st});
        return true;
    }

    bool unchanged(const QString &root, bool claimed) const
    {
        for (const Entry &entry : entries) {
            struct stat now{};
            if (::lstat(QFile::encodeName(root + entry.suffix), &now) != 0
                || !entry.matches(now, claimed && entry.suffix.isEmpty()))
                return false;
        }
        return true;
    }

    // Check that every entry can be unlinked while the source is still intact.
    // Recheck identity after claiming. Later failures can still leave a partial tree.
    bool removable() const
    {
        const uid_t user = ::geteuid();
        for (const Entry &entry : entries) {
            const QByteArray path = QFile::encodeName(source + entry.suffix);
            struct statx extra{};
            if (::statx(AT_FDCWD, path.constData(), AT_SYMLINK_NOFOLLOW, 0, &extra) == 0
                && (extra.stx_attributes
                    & (STATX_ATTR_IMMUTABLE | STATX_ATTR_APPEND | STATX_ATTR_MOUNT_ROOT)))
                return false;
            if (entry.suffix.isEmpty()) {
                // Claiming a directory changes its parent, which requires writing to it.
                if (S_ISDIR(entry.before.st_mode)
                    && ::faccessat(AT_FDCWD, path.constData(), W_OK | X_OK, AT_EACCESS) != 0)
                    return false;
                continue;
            }
            const QByteArray parent = QFile::encodeName(
                source + entry.suffix.left(entry.suffix.lastIndexOf(QLatin1Char('/'))));
            struct stat dir{};
            if (::lstat(parent.constData(), &dir) != 0
                || ::faccessat(AT_FDCWD, parent.constData(), W_OK | X_OK, AT_EACCESS) != 0)
                return false;
            if ((dir.st_mode & S_ISVTX) && user != 0 && dir.st_uid != user
                && entry.before.st_uid != user)
                return false;
        }
        return true;
    }

    enum class Outcome {
        Removed,
        Changed, // Nothing removed: the source no longer matches what was copied.
        Blocked, // Nothing removed: the source cannot be removed.
        Partial, // Some entries were removed before a failure.
    };
    struct Retirement {
        Outcome outcome;
        QString remaining;
    };

    Retirement retire() const
    {
        if (!unchanged(source, false))
            return {Outcome::Changed, source};
        if (!removable())
            return {Outcome::Blocked, source};
        QTemporaryDir hold(QFileInfo(source).absoluteDir().filePath(QStringLiteral(".karyo-move-XXXXXX")));
        if (!hold.isValid())
            return {Outcome::Blocked, source};
        // The holding area may contain the only copy of a concurrent save.
        // Never allow QTemporaryDir to clean it up automatically.
        hold.setAutoRemove(false);
        const QString root = hold.filePath(QStringLiteral("original"));
        const QString leaf = hold.filePath(QStringLiteral("item"));
        const auto removeEmptyHold = [&] { ::rmdir(QFile::encodeName(hold.path())); };
        if (!publish(source, root)) {
            removeEmptyHold();
            return {Outcome::Blocked, source};
        }
        bool complete = unchanged(root, true);
        Outcome failure = complete ? Outcome::Blocked : Outcome::Changed;
        QString remaining = source;
        for (auto it = entries.crbegin(); complete && it != entries.crend(); ++it) {
            const QString path = root + it->suffix;
            const QByteArray native = QFile::encodeName(path);
            struct stat now{};
            if (S_ISDIR(it->before.st_mode)) {
                // Removing known children changes directory times. rmdir also
                // refuses any late additions, including hidden files.
                complete = ::lstat(native, &now) == 0 && now.st_dev == it->before.st_dev
                    && now.st_ino == it->before.st_ino && ::rmdir(native) == 0;
                if (complete)
                    failure = Outcome::Partial;
                continue;
            }
            // An application with an open directory fd could still save into
            // the moved tree. Claim each leaf before checking and unlinking it.
            if (!publish(path, leaf)) {
                complete = false;
                break;
            }
            const QByteArray captured = QFile::encodeName(leaf);
            const bool same = ::lstat(captured, &now) == 0 && it->matches(now, true);
            complete = same && ::unlink(captured) == 0;
            if (complete)
                failure = Outcome::Partial;
            else if (!same && failure == Outcome::Blocked)
                failure = Outcome::Changed;
            if (!complete && !publish(leaf, path))
                remaining = hold.path();
        }
        if (!complete && !publish(root, source))
            remaining = hold.path();
        removeEmptyHold();
        if (complete)
            return {Outcome::Removed, {}};
        return {failure, remaining};
    }
};

// Directory modes wait until the whole tree is staged: a read-only directory
// accepts no children, cannot change parents and cannot be emptied on failure.
struct FileJob::StagedTree
{
    struct Directory {
        QString path;
        QFile::Permissions permissions;
    };
    QList<Directory> directories; // Children precede parents, so the root is last.
    int rootFd = -1;
    mode_t rootMode = 0;
    bool rootUnlocked = false;
    bool modesApplied = true;

    StagedTree() = default;
    Q_DISABLE_COPY(StagedTree)
    ~StagedTree()
    {
        if (rootFd >= 0)
            ::close(rootFd);
    }

    // Apply final modes, except that the root keeps owner access for publication.
    // Group and other access is final before the tree becomes visible.
    bool prepare()
    {
        if (directories.isEmpty())
            return true;
        rootFd = ::open(QFile::encodeName(directories.last().path).constData(),
                        O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        if (rootFd < 0)
            return false;
        // A volume without Unix modes can still receive a copy. Do not retire
        // the source if restoring the directory permissions failed.
        for (const Directory &directory : std::as_const(directories)) {
            if (!QFile::setPermissions(directory.path, directory.permissions))
                modesApplied = false;
        }
        struct stat st{};
        if (::fstat(rootFd, &st) != 0)
            return false;
        rootMode = st.st_mode & 07777;
        if (!(rootMode & S_IWUSR))
            rootUnlocked = ::fchmod(rootFd, rootMode | S_IWUSR) == 0;
        return true;
    }

    // Use the descriptor: the published name may already belong to something else.
    bool finish() const
    {
        if (rootUnlocked && ::fchmod(rootFd, rootMode) != 0)
            return false;
        return modesApplied;
    }

    // Only for unpublished trees. Parents come first to make children reachable.
    void unlock() const
    {
        for (auto it = directories.crbegin(); it != directories.crend(); ++it) {
            const QByteArray native = QFile::encodeName(it->path);
            struct stat st{};
            if (::lstat(native.constData(), &st) == 0 && S_ISDIR(st.st_mode))
                ::chmod(native.constData(), S_IRWXU);
        }
    }
};

void FileJob::run()
{
    const QFileInfo destination(m_target);
    if (m_kind != Kind::Delete && (!destination.isDir() || !destination.isWritable())) {
        Q_EMIT finished({tr("The destination folder is not writable.")});
        return;
    }
    qint64 total = 0;
    if (m_kind != Kind::Delete) {
        for (const QString &source : std::as_const(m_sources)) {
            const QFileInfo info(source);
            if (info.isDir() && !info.isSymLink()) {
                QDirIterator it(source, QDir::Files | QDir::Hidden | QDir::System, QDirIterator::Subdirectories);
                while (it.hasNext()) {
                    const auto entry = it.nextFileInfo();
                    if (!entry.isSymLink())
                        total += entry.size();
                }
            } else if (!info.isSymLink()) {
                total += info.size();
            }
        }
    }
    qint64 done = 0;
    for (const QString &source : std::as_const(m_sources)) {
        const QFileInfo info(source);
        if (m_kind == Kind::Delete) {
            Q_EMIT progress(done, qint64(m_sources.size()), info.fileName());
            const bool ok = info.isDir() && !info.isSymLink() ? QDir(source).removeRecursively()
                                                              : QFile::remove(source);
            if (ok)
                Q_EMIT deleted(source);
            else
                m_errors.append(tr("Could not delete %1").arg(info.fileName()));
            ++done;
            continue;
        }
        const QString sourcePath = info.canonicalFilePath();
        const QString destinationPath = destination.canonicalFilePath();
        if (!occupied(source) || info.fileName().isEmpty()
            || (!info.isSymLink() && sourcePath == QLatin1String("/"))) {
            m_errors.append(tr("Could not copy %1").arg(source));
            continue;
        }
        if (info.isDir() && !info.isSymLink()
            && (destinationPath == sourcePath || destinationPath.startsWith(sourcePath + QLatin1Char('/')))) {
            m_errors.append(tr("Cannot copy %1 into itself").arg(info.fileName()));
            continue;
        }
        const bool sameDir = destinationPath == info.absoluteDir().canonicalPath();
        if (m_kind == Kind::Move && sameDir)
            continue;
        QString name = freeName(m_target, info.fileName());
        if (name.isEmpty()) {
            m_errors.append(tr("No available name for %1").arg(info.fileName()));
            continue;
        }
        QString target = QDir(m_target).filePath(name);
        if (m_kind == Kind::Move && publish(source, target)) {
            done += info.isDir() ? 0 : info.size();
            Q_EMIT progress(done, total, name);
            continue;
        }
        // Stage the complete tree on the destination filesystem. Failed copies remain
        // unpublished, and moves retain their source until publication succeeds.
        QTemporaryDir staging(QDir(m_target).filePath(QStringLiteral(".karyo-copy-XXXXXX")));
        if (!staging.isValid()) {
            m_errors.append(tr("Could not create a temporary copy in %1").arg(m_target));
            continue;
        }
        const QString payload = staging.filePath(QStringLiteral("payload"));
        MoveSnapshot snapshot{source, {}};
        StagedTree staged;
        const auto discard = [&] {
            staged.unlock();
            if (!staging.remove())
                m_errors.append(tr("Could not remove the temporary copy at %1").arg(staging.path()));
        };
        if (!copyPath(source, payload, done, total, staged, m_kind == Kind::Move ? &snapshot : nullptr)) {
            discard();
            continue;
        }
        const bool prepared = staged.prepare();
        bool published = false;
        for (int attempt = 0; prepared && attempt < 100; ++attempt) {
            if (publish(payload, target)) {
                published = true;
                break;
            }
            if (errno != EEXIST && errno != ENOTEMPTY)
                break;
            name = freeName(m_target, info.fileName());
            if (name.isEmpty())
                break;
            target = QDir(m_target).filePath(name);
        }
        if (!published) {
            m_errors.append(tr("Could not publish the copy of %1").arg(info.fileName()));
            discard();
            continue;
        }
        if (!staged.finish()) {
            m_errors.append(m_kind == Kind::Move
                ? tr("Copied to %1, but its permissions could not be restored. The original was kept at %2.")
                      .arg(target, source)
                : tr("Copied to %1, but its permissions could not be restored.").arg(target));
            continue;
        }
        if (m_kind == Kind::Move) {
            const MoveSnapshot::Retirement retired = snapshot.retire();
            switch (retired.outcome) {
            case MoveSnapshot::Outcome::Removed:
                break;
            case MoveSnapshot::Outcome::Changed:
                m_errors.append(tr("Move incomplete. Copied to %1, but the original changed during the move. "
                                   "Nothing was deleted from it. Compare the copy with the original at %2.")
                                    .arg(target, retired.remaining));
                break;
            case MoveSnapshot::Outcome::Blocked:
                m_errors.append(tr("Move incomplete. The complete copy is at %1. The original cannot be removed. "
                                   "Nothing was deleted from it, and it remains at %2.")
                                    .arg(target, retired.remaining));
                break;
            case MoveSnapshot::Outcome::Partial:
                m_errors.append(tr("Move incomplete. The complete copy is at %1. Only part of the original "
                                   "was removed. Check the remaining files at %2.")
                                    .arg(target, retired.remaining));
                break;
            }
        }
    }
    Q_EMIT finished(m_errors);
}

bool FileJob::copyPath(const QString &source, const QString &target, qint64 &done, qint64 total,
                       StagedTree &staged, MoveSnapshot *move)
{
    if (move && !move->record(source)) {
        m_errors.append(tr("Cannot verify the source of %1").arg(source));
        return false;
    }
    namespace fs = std::filesystem;
    const QFileInfo info(source);
    const fs::path from(QFile::encodeName(source).constData()), to(QFile::encodeName(target).constData());
    std::error_code error;
    if (info.isSymLink()) {
        const auto link = fs::read_symlink(from, error);
        if (!error)
            fs::create_symlink(link, to, error); // Preserve relative and dangling links verbatim.
        if (error)
            m_errors.append(tr("Could not copy the link %1").arg(info.fileName()));
        return !error;
    }
    if (info.isDir()) {
        fs::create_directory(to, error);
        if (error) {
            m_errors.append(tr("Could not create %1").arg(QFileInfo(target).fileName()));
            return false;
        }
        fs::directory_iterator it(from, error);
        while (!error && it != fs::directory_iterator()) {
            const QString child = QFile::decodeName(it->path().c_str());
            if (!copyPath(child, QDir(target).filePath(QFileInfo(child).fileName()), done, total, staged, move))
                return false;
            it.increment(error);
        }
        if (error) {
            m_errors.append(tr("Could not read the folder %1").arg(info.fileName()));
            return false;
        }
        staged.directories.append(StagedTree::Directory{target, info.permissions()});
        return true;
    }
    if (!info.isFile()) {
        m_errors.append(tr("Cannot copy the special file %1").arg(info.fileName()));
        return false;
    }
    QFile in(source), out(target);
    if (!in.open(QIODevice::ReadOnly) || !out.open(QIODevice::WriteOnly | QIODevice::NewOnly)) {
        m_errors.append(tr("Could not copy %1").arg(info.fileName()));
        return false;
    }
    struct stat opened{};
    if (move && (::fstat(in.handle(), &opened) || !move->entries.last().matches(opened))) {
        m_errors.append(tr("The source changed while copying %1").arg(source));
        return false;
    }
    while (true) {
        const QByteArray buffer = in.read(4 * 1024 * 1024);
        if (buffer.isEmpty()) {
            if (in.error() == QFileDevice::NoError)
                break;
            m_errors.append(tr("Could not read %1").arg(info.fileName()));
            return false;
        }
        if (out.write(buffer) != buffer.size()) {
            m_errors.append(tr("Not enough space to copy %1").arg(info.fileName()));
            return false;
        }
        done += buffer.size();
        Q_EMIT progress(done, total, info.fileName());
    }
    if (move && (::fstat(in.handle(), &opened) || !move->entries.last().matches(opened, true))) {
        m_errors.append(tr("The source changed while copying %1").arg(source));
        return false;
    }
    if (!out.flush() || (move && ::fsync(out.handle()) != 0)) {
        m_errors.append(tr("Could not finish writing %1").arg(info.fileName()));
        return false;
    }
    out.setPermissions(in.permissions());
    out.setFileTime(info.lastModified(), QFileDevice::FileModificationTime);
    return true;
}
