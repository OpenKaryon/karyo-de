// SPDX-License-Identifier: GPL-3.0-or-later
#include "capture.h"
#include <QApplication>
#include <QBuffer>
#include <QClipboard>
#include <QDir>
#include <QFile>
#include <QImageReader>
#include <QImageWriter>
#include <QTemporaryDir>
#include <QTest>

class CaptureTest : public QObject
{
    Q_OBJECT
    QTemporaryDir m_root;
    QString m_command;
    void script(const QByteArray &body)
    {
        QFile file(m_command);
        QVERIFY(file.open(QIODevice::WriteOnly));
        file.write("#!/bin/sh\n" + body + "\n");
        file.close();
        QVERIFY(QFile::setPermissions(m_command, QFile::ReadOwner | QFile::WriteOwner | QFile::ExeOwner));
    }
    static QByteArray contents(const QString &path)
    {
        QFile file(path);
        return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
    }
private Q_SLOTS:
    void clipboardSuccessFailureAndTimeout()
    {
        QVERIFY(m_root.isValid());
        m_command = m_root.filePath(QStringLiteral("wl-copy"));
        const QString copied = m_root.filePath(QStringLiteral("clipboard.png"));
        const QByteArray oldPath = qgetenv("PATH");
        qputenv("PATH", m_root.path().toUtf8() + ":" + oldPath);
        qputenv("KARYO_QA_CAPTURE_PATH", copied.toUtf8());
        QImage sentinel(1, 1, QImage::Format_RGB32); sentinel.fill(Qt::white);
        QImage image(32, 24, QImage::Format_RGB32); image.fill(Qt::blue);
        QGuiApplication::clipboard()->setImage(sentinel);
        script("/bin/cat > \"$KARYO_QA_CAPTURE_PATH\"\nexit 0");
        Capture::copy(image);
        QCOMPARE(QImage(copied).convertToFormat(image.format()), image);
        QCOMPARE(QGuiApplication::clipboard()->image(), sentinel);
        script("exit 7");
        Capture::copy(image);
        QCOMPARE(QGuiApplication::clipboard()->image(), image);
        QGuiApplication::clipboard()->setImage(sentinel);
        script("exec /bin/sleep 10");
        Capture::copy(image);
        QCOMPARE(QGuiApplication::clipboard()->image(), image);
        qputenv("PATH", oldPath);
    }
    void atomicSaveAndFailure()
    {
        const QString path = m_root.filePath(QStringLiteral("saved.png"));
        QImage image(32, 24, QImage::Format_RGB32); image.fill(Qt::red);
        QString error;
        QVERIFY2(Capture::save(image, path, &error), qPrintable(error));
        QCOMPARE(QImage(path).convertToFormat(image.format()), image);
        const QString directory = m_root.filePath(QStringLiteral("not-a-file.png"));
        QVERIFY(QDir().mkdir(directory));
        QVERIFY(!Capture::save(image, directory, &error));
        QVERIFY(!error.isEmpty());
        QVERIFY(QFileInfo(directory).isDir());
        QCOMPARE(QImage(path).convertToFormat(image.format()), image);
    }
    void suffixNamesTheFormat_data()
    {
        QTest::addColumn<QString>("name");
        QTest::addColumn<QByteArray>("format");
        QTest::newRow("png") << QStringLiteral("shot.png") << QByteArray("png");
        QTest::newRow("jpg") << QStringLiteral("shot.jpg") << QByteArray("jpeg");
        QTest::newRow("jpeg") << QStringLiteral("shot.jpeg") << QByteArray("jpeg");
        QTest::newRow("upper case") << QStringLiteral("SHOT.JPEG") << QByteArray("jpeg");
        QTest::newRow("bmp") << QStringLiteral("shot.bmp") << QByteArray("bmp");
        QTest::newRow("webp") << QStringLiteral("shot.webp") << QByteArray("webp");
        QTest::newRow("no suffix") << QStringLiteral("shot") << QByteArray("png");
    }
    void suffixNamesTheFormat()
    {
        QFETCH(QString, name);
        QFETCH(QByteArray, format);
        if (format == "webp" && !QImageWriter::supportedImageFormats().contains(format))
            QSKIP("No WebP writer is installed; missingCodecKeepsTheFile covers this.");
        QTemporaryDir folder;
        QVERIFY(folder.isValid());
        const QString path = folder.filePath(name);
        QImage image(32, 24, QImage::Format_ARGB32_Premultiplied); image.fill(Qt::red);
        QString error;
        QVERIFY2(Capture::save(image, path, &error), qPrintable(error));
        // From the bytes alone: a reader given the name may trust its suffix.
        QByteArray bytes = contents(path);
        QBuffer stored(&bytes);
        QVERIFY(stored.open(QIODevice::ReadOnly));
        QCOMPARE(QImageReader::imageFormat(&stored), format);
        QCOMPARE(QImage::fromData(bytes).size(), image.size());
    }
    void missingCodecKeepsTheFile_data()
    {
        QTest::addColumn<QString>("suffix");
        QTest::newRow("unknown") << QStringLiteral("unwritable");
        QTest::newRow("webp") << QStringLiteral("webp");
    }
    void missingCodecKeepsTheFile()
    {
        QFETCH(QString, suffix);
        if (QImageWriter::supportedImageFormats().contains(suffix.toLatin1()))
            QSKIP("A writer for this format is installed; suffixNamesTheFormat covers it.");
        QTemporaryDir folder;
        QVERIFY(folder.isValid());
        const QString name = QStringLiteral("shot.") + suffix;
        const QString path = folder.filePath(name);
        QImage image(32, 24, QImage::Format_RGB32); image.fill(Qt::red);
        const auto files = [&folder] {
            return QDir(folder.path()).entryList(QDir::AllEntries | QDir::Hidden | QDir::NoDotAndDotDot);
        };
        QString error;
        QVERIFY(!Capture::save(image, path, &error));
        QVERIFY(!error.isEmpty());
        QCOMPARE(files(), QStringList());
        QFile previous(path);
        QVERIFY(previous.open(QIODevice::WriteOnly));
        QCOMPARE(previous.write("previous"), qint64(8));
        previous.close();
        QVERIFY(!Capture::save(image, path, &error));
        QCOMPARE(contents(path), QByteArray("previous"));
        QCOMPARE(files(), QStringList(name));
    }
};
QTEST_MAIN(CaptureTest)
#include "capturetest.moc"
