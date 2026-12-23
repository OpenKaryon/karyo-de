// SPDX-License-Identifier: GPL-3.0-or-later
#include "imageview.h"
#include <QFile>
#include <QImageReader>
#include <QImageWriter>
#include <QDateTime>
#include <QFileInfo>
#include <QTemporaryDir>
#include <QtEndian>
#include <QtTest>

namespace {

QByteArray contents(const QString &path)
{
    QFile file(path);
    return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray();
}

bool put(const QString &path, const QByteArray &bytes)
{
    QFile file(path);
    return file.open(QIODevice::WriteOnly) && file.write(bytes) == bytes.size();
}

QImage decoded(const QString &path)
{
    QImageReader reader(path);
    reader.setAutoTransform(true);
    return reader.read();
}

QImage turned(const QImage &image, int quarterTurns)
{
    return image.transformed(QTransform().rotate(90 * quarterTurns));
}

// Every pixel differs from its neighbors, so any loss shows.
QImage detailed(const QSize &size)
{
    QImage image(size, QImage::Format_RGB32);
    for (int y = 0; y < size.height(); ++y) {
        for (int x = 0; x < size.width(); ++x)
            image.setPixel(x, y, qRgb(x * 37 % 256, y * 53 % 256, x * y * 11 % 256));
    }
    return image;
}

// A little-endian EXIF segment with one SHORT entry.
QByteArray exif(quint16 tag, quint16 value)
{
    QByteArray segment = QByteArray::fromHex(
        "ffe1002245786966000049492a0008000000010000000300010000000000000000000000");
    qToLittleEndian(tag, segment.data() + 20);
    qToLittleEndian(value, segment.data() + 28);
    return segment;
}

} // namespace

class ImageTest : public QObject
{
    Q_OBJECT
private Q_SLOTS:
    void rotationPublishesReadablePixels()
    {
        QTemporaryDir dir;
        const QString path = dir.filePath("sample.png");
        QImage input(20, 30, QImage::Format_RGB32);
        input.fill(Qt::red);
        input.setPixelColor(0, 0, Qt::blue);
        QVERIFY(input.save(path));
        ImageView view;
        view.resize(400, 300);
        QVERIFY(view.open(path));
        QCOMPARE(view.pictureSize(), QSize(20, 30));
        view.rotate(1);
        QString error;
        QVERIFY2(view.saveRotation(&error), qPrintable(error));
        const QImage saved(path);
        QCOMPARE(saved.size(), QSize(30, 20));
        QCOMPARE(saved.pixelColor(29, 0), QColor(Qt::blue));
        QCOMPARE(view.rotation(), 0);
        QVERIFY(view.isFitted());
    }
    void unsupportedWriterPreservesOriginal()
    {
        QTemporaryDir dir;
        const QString path = dir.filePath("read-only-format.gif");
        const QByteArray original = QByteArray::fromHex(
            "47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b");
        QFile file(path);
        QVERIFY(file.open(QIODevice::WriteOnly));
        QCOMPARE(file.write(original), qint64(original.size()));
        file.close();
        ImageView view;
        QVERIFY(view.open(path));
        view.rotate(1);
        QString error;
        QVERIFY(!view.saveRotation(&error));
        QVERIFY(!error.isEmpty());
        QVERIFY(file.open(QIODevice::ReadOnly));
        QCOMPARE(file.readAll(), original);
        QVERIFY(QImageReader(path).canRead());
    }
    void jpegOrientationTurnsWithoutRecompression()
    {
        QTemporaryDir dir;
        const QString path = dir.filePath("camera.jpg");
        QVERIFY(detailed({64, 48}).save(path, "JPEG", 90));
        const QByteArray plain = contents(path);
        ImageView view;
        for (int orientation = 1; orientation <= 8; ++orientation) {
            for (int turns = 1; turns <= 3; ++turns) {
                QByteArray before = plain;
                before.insert(2, exif(0x0112, quint16(orientation)));
                QVERIFY(put(path, before));
                QVERIFY(view.open(path));
                const QImage expected = turned(decoded(path), turns);
                view.rotate(turns);
                QString error;
                QVERIFY2(view.saveRotation(&error), qPrintable(error));
                QCOMPARE(decoded(path), expected);
                QCOMPARE(view.pictureSize(), expected.size());
                // Only the orientation itself differs in the file.
                const QByteArray after = contents(path);
                QCOMPARE(after.size(), before.size());
                int changed = 0;
                for (qsizetype i = 0; i < after.size(); ++i)
                    changed += after.at(i) != before.at(i);
                QCOMPARE(changed, 1);
            }
        }
    }
    void repeatedJpegSavesKeepEveryPixel()
    {
        QTemporaryDir dir;
        const QString path = dir.filePath("plain.jpg");
        QVERIFY(detailed({64, 48}).save(path, "JPEG", 90));
        const QImage original = decoded(path);
        ImageView view;
        QVERIFY(view.open(path));
        for (int turns = 1; turns <= 4; ++turns) {
            view.rotate(1);
            QString error;
            QVERIFY2(view.saveRotation(&error), qPrintable(error));
            QCOMPARE(decoded(path), turned(original, turns));
        }
    }
    void jpegExifWithoutOrientationStillTurns()
    {
        QTemporaryDir dir;
        const QString path = dir.filePath("untagged.jpg");
        QVERIFY(detailed({64, 48}).save(path, "JPEG", 90));
        QByteArray bytes = contents(path);
        bytes.insert(2, exif(0x0128, 2));
        QVERIFY(put(path, bytes));
        ImageView view;
        QVERIFY(view.open(path));
        view.rotate(1);
        QString error;
        QVERIFY2(view.saveRotation(&error), qPrintable(error));
        QCOMPARE(decoded(path).size(), QSize(48, 64));
    }
    void losslessFormatsKeepPixels_data()
    {
        QTest::addColumn<QByteArray>("format");
        QTest::newRow("png") << QByteArray("png");
        QTest::newRow("bmp") << QByteArray("bmp");
        QTest::newRow("webp") << QByteArray("webp");
    }
    void losslessFormatsKeepPixels()
    {
        QFETCH(QByteArray, format);
        if (!QImageWriter::supportedImageFormats().contains(format))
            QSKIP("No writer for this format is installed.");
        QTemporaryDir dir;
        const QString path = dir.filePath("sample." + QString::fromLatin1(format));
        QVERIFY(detailed({64, 48}).save(path, format.constData(), 100));
        const QImage expected = turned(decoded(path), 1).convertToFormat(QImage::Format_RGB32);
        ImageView view;
        QVERIFY(view.open(path));
        view.rotate(1);
        QString error;
        QVERIFY2(view.saveRotation(&error), qPrintable(error));
        QCOMPARE(decoded(path).convertToFormat(QImage::Format_RGB32), expected);
    }
    void rotatedPngStaysCompressed()
    {
        QTemporaryDir dir;
        const QString path = dir.filePath("flat.png");
        QImage input(400, 300, QImage::Format_RGB32);
        input.fill(Qt::red);
        QVERIFY(input.save(path));
        ImageView view;
        QVERIFY(view.open(path));
        view.rotate(1);
        QString error;
        QVERIFY2(view.saveRotation(&error), qPrintable(error));
        QVERIFY(QFileInfo(path).size() < 400 * 300);
    }
    void severalPicturesAreNotReducedToOne()
    {
        QTemporaryDir dir;
        const QString animation = dir.filePath("animated.gif");
        const QByteArray frame = QByteArray::fromHex("21f90401000000002c0000000001000100000202440100");
        QVERIFY(put(animation, QByteArray::fromHex("47494638396101000100800000000000ffffff") + frame + frame
                                   + QByteArray::fromHex("3b")));
        QStringList paths{animation};
        if (QImageWriter::supportedImageFormats().contains("ico")) {
            const QString icons = dir.filePath("sizes.ico");
            QVERIFY(detailed({16, 16}).save(icons, "ICO"));
            const QByteArray single = contents(icons);
            const QByteArray data = single.mid(22);
            QByteArray first = single.mid(6, 16);
            QByteArray second = first;
            qToLittleEndian(quint32(38), first.data() + 12);
            qToLittleEndian(quint32(38 + data.size()), second.data() + 12);
            QVERIFY(put(icons, single.left(4) + QByteArray::fromHex("0200") + first + second + data + data));
            paths.append(icons);
        }
        for (const QString &path : std::as_const(paths)) {
            const QByteArray original = contents(path);
            QCOMPARE(QImageReader(path).imageCount(), 2);
            ImageView view;
            QVERIFY(view.open(path));
            view.rotate(1);
            QString error;
            QVERIFY(!view.saveRotation(&error));
            QVERIFY(!error.isEmpty());
            QCOMPARE(contents(path), original);
        }
    }
    void replacementWithSameSizeAndTimeIsNotTurned()
    {
        QTemporaryDir dir;
        const QString path = dir.filePath("picture.bmp"), next = dir.filePath("new.bmp");
        QImage picture(32, 24, QImage::Format_RGB32);
        picture.fill(Qt::blue);
        QVERIFY(picture.save(path));
        const auto original = QFileInfo(path).lastModified();
        ImageView view;
        QVERIFY(view.open(path));
        view.rotate(1);
        picture.fill(Qt::red);
        QVERIFY(picture.save(next));
        QFile replacement(next);
        QVERIFY(replacement.open(QIODevice::ReadWrite));
        QVERIFY(replacement.setFileTime(original, QFileDevice::FileModificationTime));
        replacement.close();
        QCOMPARE(QFileInfo(next).size(), QFileInfo(path).size());
        QCOMPARE(QFileInfo(next).lastModified(), original);
        QVERIFY(QFile::remove(path));
        QVERIFY(replacement.rename(path));
        const auto before = contents(path);
        QString error;
        QVERIFY(!view.saveRotation(&error));
        QCOMPARE(contents(path), before);
    }
    void replacedFileIsNotTurned()
    {
        QTemporaryDir dir;
        const QString path = dir.filePath("replaced.png");
        QImage input(20, 30, QImage::Format_RGB32);
        input.fill(Qt::red);
        QVERIFY(input.save(path));
        ImageView view;
        QVERIFY(view.open(path));
        view.rotate(1);
        QVERIFY(detailed({64, 48}).save(path));
        const QByteArray replacement = contents(path);
        QString error;
        QVERIFY(!view.saveRotation(&error));
        QVERIFY(!error.isEmpty());
        QCOMPARE(contents(path), replacement);
        // Opened again, the new picture can be turned.
        QVERIFY(view.open(path));
        view.rotate(1);
        QVERIFY2(view.saveRotation(&error), qPrintable(error));
        QCOMPARE(QImage(path).size(), QSize(48, 64));
    }
    void zoomDoesNotMixInReplacedFile()
    {
        QTemporaryDir dir;
        const QString path = dir.filePath("wide.png");
        QImage input(3000, 40, QImage::Format_RGB32);
        input.fill(Qt::red);
        QVERIFY(input.save(path));
        ImageView view;
        view.resize(400, 300);
        QVERIFY(view.open(path));
        QVERIFY(detailed({3000, 80}).save(path));
        view.zoomTo(1.0);
        QCOMPARE(view.grab().toImage().pixelColor(200, 150), QColor(Qt::red));
    }
    void failedOpenForgetsPreviousPicture()
    {
        QTemporaryDir dir;
        const QString good = dir.filePath("good.png");
        const QString broken = dir.filePath("broken.png");
        QVERIFY(detailed({64, 48}).save(good));
        const QByteArray bytes = contents(good);
        QVERIFY(put(broken, bytes.left(bytes.size() / 2)));
        ImageView view;
        view.resize(400, 300);
        QVERIFY(view.open(good));
        view.zoomTo(4.0);
        QVERIFY(!view.open(broken));
        QVERIFY(!view.error().isEmpty());
        QVERIFY(view.pictureSize().isEmpty());
        QVERIFY(view.isFitted());
        QCOMPARE(view.scale(), 1.0);
    }
    void fitReadsThePixelsItShows()
    {
        QTemporaryDir dir;
        const QString path = dir.filePath("stripes.png");
        QImage input(3000, 100, QImage::Format_RGB32);
        for (int y = 0; y < input.height(); ++y) {
            for (int x = 0; x < input.width(); ++x)
                input.setPixel(x, y, x % 2 ? qRgb(255, 255, 255) : qRgb(0, 0, 0));
        }
        QVERIFY(input.save(path));
        ImageView view;
        view.resize(3100, 200);
        QVERIFY(view.open(path));
        QCOMPARE(view.scale(), 1.0);
        const QImage shown = view.grab().toImage();
        for (int x : {0, 1, 1000, 1001, 2998, 2999})
            QCOMPARE(shown.pixelColor(50 + x, 100), QColor(x % 2 ? Qt::white : Qt::black));
    }
    void fitInTinyViewKeepsPositiveScale()
    {
        QTemporaryDir dir;
        const QString path = dir.filePath("sample.png");
        QVERIFY(detailed({64, 48}).save(path));
        ImageView view;
        view.resize(20, 20);
        QVERIFY(view.open(path));
        QVERIFY(view.scale() > 0);
    }
};
QTEST_MAIN(ImageTest)
#include "imagetest.moc"
