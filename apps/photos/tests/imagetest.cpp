// SPDX-License-Identifier: GPL-3.0-or-later
#include "imageview.h"
#include "photoswindow.h"
#include <QAbstractButton>
#include <QApplication>
#include <QFile>
#include <QImageReader>
#include <QImageWriter>
#include <QDateTime>
#include <QFileInfo>
#include <QLabel>
#include <QMessageBox>
#include <QSettings>
#include <QTemporaryDir>
#include <QThreadPool>
#include <QTimer>
#include <QtEndian>
#include <QtTest>

#include <memory>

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
    QTemporaryDir m_home;
    std::unique_ptr<PhotosWindow> m_window;

    // 1.png, 2.png and so on.
    static QStringList pictures(const QTemporaryDir &dir, int count)
    {
        QStringList paths;
        for (int n = 1; n <= count; ++n) {
            const QString path = dir.filePath(QString::number(n) + ".png");
            if (detailed({64, 48}).save(path))
                paths.append(path);
        }
        return paths;
    }
    // Active, so that its shortcuts work; the slides wait for nextSlide().
    bool openWindow(const QString &path)
    {
        m_window = std::make_unique<PhotosWindow>();
        m_window->m_slideshow->setInterval(60 * 60 * 1000);
        m_window->openFile(path);
        m_window->show();
        if (!m_window->m_info->isVisible())
            m_window->toggleInfo();
        m_window->activateWindow();
        return QTest::qWaitForWindowActive(m_window.get());
    }
    void press(Qt::Key key, Qt::KeyboardModifiers modifiers = Qt::NoModifier)
    {
        QTest::keyClick(m_window->windowHandle(), key, modifiers);
    }
    void nextSlide()
    {
        QMetaObject::invokeMethod(m_window->m_slideshow, "timeout", Qt::DirectConnection);
        QCoreApplication::processEvents();
    }
    int visibleControls() const
    {
        const QList<QWidget *> controls{m_window->m_previous, m_window->m_next, m_window->m_filmstrip,
                                        m_window->m_info};
        int visible = 0;
        for (const QWidget *control : controls)
            visible += control->isVisible();
        return visible;
    }
private Q_SLOTS:
    void initTestCase()
    {
        QVERIFY(m_home.isValid());
        // The window's settings, gallery folder and Trash stay in here.
        for (const char *variable : {"HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME"})
            qputenv(variable, m_home.path().toUtf8());
        QSettings::setPath(QSettings::NativeFormat, QSettings::UserScope, m_home.path());
        // Closing one test window must not post a quit that closes the next one.
        QApplication::setQuitOnLastWindowClosed(false);
    }
    void cleanup()
    {
        // Thumbnails still being decoded report back to the window.
        QThreadPool::globalInstance()->waitForDone();
        m_window.reset();
    }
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
    void slideshowHidesControlsUntilItEnds()
    {
        QTemporaryDir dir;
        const QStringList paths = pictures(dir, 3);
        QCOMPARE(paths.size(), 3);
        QVERIFY(openWindow(paths.at(1)));
        QCOMPARE(visibleControls(), 4);
        press(Qt::Key_F5);
        QVERIFY(m_window->isFullScreen());
        QCOMPARE(visibleControls(), 0);
        for (int index : {2, 0, 1}) {
            nextSlide();
            QCOMPARE(m_window->m_current, index);
            QCOMPARE(visibleControls(), 0);
        }
        for (Qt::Key key : {Qt::Key_Left, Qt::Key_Right, Qt::Key_Home, Qt::Key_End}) {
            press(key);
            QCOMPARE(visibleControls(), 0);
        }
        press(Qt::Key_Escape);
        QVERIFY(!m_window->isFullScreen());
        // The last picture has no next arrow.
        QCOMPARE(visibleControls(), 3);
        QVERIFY(!m_window->m_next->isVisible());
        QVERIFY(m_window->m_infoText->text().contains("3.png"));
        press(Qt::Key_Right);
        QCOMPARE(m_window->m_current, 2);
        press(Qt::Key_Left);
        QCOMPARE(m_window->m_current, 1);
        QCOMPARE(visibleControls(), 4);
    }
    void slideshowReturnsToWindowState_data()
    {
        QTest::addColumn<bool>("maximized");
        QTest::addColumn<bool>("fullScreen");
        QTest::newRow("normal") << false << false;
        QTest::newRow("maximized") << true << false;
        QTest::newRow("full-screen") << false << true;
        QTest::newRow("full-screen-from-maximized") << true << true;
    }
    void slideshowReturnsToWindowState()
    {
        QFETCH(bool, maximized);
        QFETCH(bool, fullScreen);
        QTemporaryDir dir;
        QVERIFY(openWindow(pictures(dir, 2).value(0)));
        if (maximized)
            m_window->showMaximized();
        if (fullScreen)
            press(Qt::Key_F11);
        // Holding F5 starts it repeatedly.
        press(Qt::Key_F5);
        press(Qt::Key_F5);
        nextSlide();
        QVERIFY(m_window->isFullScreen());
        press(Qt::Key_Escape);
        QVERIFY(!m_window->m_slideshow->isActive());
        QCOMPARE(m_window->isMaximized(), maximized);
        QCOMPARE(m_window->isFullScreen(), fullScreen);
        QTRY_COMPARE(m_window->m_next->y(), (m_window->m_stage->height() - m_window->m_next->height()) / 2);

        // F11 leaves full screen. Esc then ends the slideshow in the window.
        press(Qt::Key_F5);
        press(Qt::Key_F11);
        nextSlide();
        QVERIFY(m_window->m_slideshow->isActive());
        QCOMPARE(visibleControls(), 0);
        press(Qt::Key_Escape);
        QVERIFY(!m_window->m_slideshow->isActive());
        QVERIFY(m_window->m_filmstrip->isVisible());
        QCOMPARE(m_window->isMaximized(), maximized);
        QVERIFY(!m_window->isFullScreen());
    }
    void slideshowKeepsUnsavedRotation()
    {
        QTemporaryDir dir;
        QVERIFY(openWindow(pictures(dir, 1).value(0)));
        const auto *view = m_window->m_view;
        press(Qt::Key_R, Qt::ControlModifier);
        press(Qt::Key_F5);
        nextSlide(); // The only picture again.
        QCOMPARE(view->rotation(), 3);
        press(Qt::Key_R, Qt::ControlModifier);
        m_window->m_view->zoomTo(2.0);
        press(Qt::Key_Escape);
        QVERIFY(!m_window->isFullScreen());
        QCOMPARE(view->rotation(), 2);
        QCOMPARE(view->scale(), 2.0);
        QVERIFY(m_window->m_saveRotation->isVisible());
    }
    void automaticAdvanceDoesNotDiscardARotation()
    {
        QTemporaryDir dir;
        const auto paths = pictures(dir, 2);
        QCOMPARE(paths.size(), 2);
        QVERIFY(openWindow(paths.first()));
        press(Qt::Key_F5);
        press(Qt::Key_R, Qt::ControlModifier);
        press(Qt::Key_Home);
        nextSlide();
        QVERIFY(!m_window->m_slideshow->isActive());
        QCOMPARE(m_window->m_view->path(), paths.first());
        QCOMPARE(m_window->m_view->rotation(), 3);
        QVERIFY(m_window->m_saveRotation->isVisible());
    }

    void leavingThePictureEndsSlideshow_data()
    {
        QTest::addColumn<bool>("gallery");
        QTest::newRow("gallery") << true;
        QTest::newRow("another-file") << false;
    }
    void leavingThePictureEndsSlideshow()
    {
        QFETCH(bool, gallery);
        QTemporaryDir dir, other;
        const QString next = pictures(other, 2).value(1);
        QVERIFY(openWindow(pictures(dir, 2).value(0)));
        m_window->showMaximized();
        press(Qt::Key_F5);
        if (gallery) {
            // The title strip stays within reach during the slideshow.
            for (auto *button : m_window->m_viewerTitle->findChildren<QAbstractButton *>()) {
                if (button->accessibleName() == "Gallery (Esc)")
                    button->click();
            }
            QVERIFY(!m_window->m_viewer->isVisible());
        } else {
            m_window->openFile(next);
        }
        QVERIFY(!m_window->m_slideshow->isActive());
        QVERIFY(m_window->isMaximized());
        QVERIFY(!m_window->isFullScreen());
        if (gallery)
            m_window->openFile(next);
        QCOMPARE(m_window->m_view->path(), next);
        QCOMPARE(visibleControls(), 3);
        QVERIFY(!m_window->m_next->isVisible());
    }
    void deletingDuringSlideshowKeepsTheList()
    {
        QTemporaryDir dir;
        const QStringList paths = pictures(dir, 2);
        QVERIFY(openWindow(paths.value(0)));
        press(Qt::Key_F5);
        QTimer answer;
        connect(&answer, &QTimer::timeout, this, [this] {
            auto *box = qobject_cast<QMessageBox *>(QApplication::activeModalWidget());
            if (!box)
                return;
            nextSlide(); // Due while the question is open.
            for (auto *button : box->buttons()) {
                if (box->buttonRole(button) == QMessageBox::DestructiveRole) {
                    button->click();
                    return;
                }
            }
            box->reject();
        });
        answer.start(10);
        m_window->deleteCurrent();
        QCOMPARE(m_window->m_paths, paths.mid(1));
        QVERIFY(m_window->m_slideshow->isActive());
        // Without pictures there is only the gallery, in the ordinary window.
        m_window->deleteCurrent();
        QVERIFY(m_window->m_paths.isEmpty());
        QVERIFY(!m_window->m_slideshow->isActive());
        QVERIFY(!m_window->m_viewer->isVisible());
        QVERIFY(!m_window->isFullScreen());
    }
};
QTEST_MAIN(ImageTest)
#include "imagetest.moc"
