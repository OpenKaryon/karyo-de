// SPDX-License-Identifier: GPL-3.0-or-later
#include "camerawindow.h"
#include <karyo/ui/style.h>
#include <karyo/ui/theme.h>
#include <QApplication>
#include <QLabel>
#include <QtTest>

class CameraTest : public QObject
{
    Q_OBJECT
private Q_SLOTS:
    void initTestCase()
    {
        QVERIFY2(QMediaDevices::videoInputs().isEmpty(), "Run only in the disposable no-camera fixture");
        // Closing one test window must not post a quit that closes the next one.
        QApplication::setQuitOnLastWindowClosed(false);
        Karyo::Ui::applyStyle();
    }

    void previewTextFollowsTheme()
    {
        using namespace Karyo::Ui;
        CameraWindow window;
        window.show();
        for (auto scheme : {ColorScheme::Light, ColorScheme::Dark, ColorScheme::Light}) {
            Theme::setScheme(scheme);
            QCoreApplication::processEvents();
            const auto *label = window.m_placeholder;
            QVERIFY(label->isVisible());
            QCOMPARE(label->palette().color(label->foregroundRole()), Theme::current().text);
            // Check the composited preview too, including the parent background.
            const auto area = QRect(label->mapTo(&window, QPoint()), label->size());
            const QImage preview = window.grab(area).toImage();
            QVERIFY(!preview.isNull());
            const auto background = preview.pixel(4, 4);
            QCOMPARE(background, Theme::current().pane.rgba());
            int contrast = 0;
            for (int y = 0; y < preview.height(); ++y) {
                for (int x = 0; x < preview.width(); ++x)
                    contrast = qMax(contrast, qAbs(qGray(preview.pixel(x, y)) - qGray(background)));
            }
            QVERIFY2(contrast > 120, "Missing or low-contrast preview message");
        }
    }

    void unavailableDevicesRemainUsable()
    {
        CameraWindow window;
        window.show();
        bool message = false;
        for (auto *label : window.findChildren<QLabel *>())
            message |= label->text() == QStringLiteral("No camera detected.");
        QVERIFY(message);
        int unavailable = 0;
        for (auto *button : window.findChildren<Karyo::Ui::PillButton *>()) {
            if (button->text() == QStringLiteral("Take photo")
                || button->text() == QStringLiteral("Record video")
                || button->text() == QStringLiteral("Open folder")) {
                QVERIFY(!button->isEnabled());
                ++unavailable;
            }
        }
        QCOMPARE(unavailable, 3);
        QVERIFY(window.close());
    }

    void closeWaitsForPendingPhoto()
    {
        CameraWindow window;
        window.show();
        window.m_photoPending = true;
        QVERIFY(!window.close());
        QVERIFY(window.isVisible());

        const QString path = QStringLiteral("/synthetic/photo.jpg");
        Q_EMIT window.m_photo.imageSaved(1, path);
        QCOMPARE(window.m_lastCapture, path);
        QTRY_VERIFY(!window.isVisible());
    }

    void closeContinuesAfterFailedPhoto()
    {
        CameraWindow window;
        window.show();
        window.m_photoPending = true;
        QVERIFY(!window.close());
        Q_EMIT window.m_photo.errorOccurred(1, QImageCapture::ResourceError, QStringLiteral("disk full"));
        QVERIFY(window.m_lastCapture.isEmpty());
        QTRY_VERIFY(!window.isVisible());
    }

    void secondCloseDoesNotWaitForPhoto()
    {
        CameraWindow window;
        window.show();
        window.m_photoPending = true;
        QVERIFY(!window.close());
        QVERIFY(window.close());
    }

    void inactiveCameraReleasesPendingPhoto()
    {
        CameraWindow window;
        window.show();
        window.m_photoPending = true;
        Q_EMIT window.m_camera.activeChanged(false);
        QVERIFY(!window.m_photoPending);
        QCOMPARE(window.m_status->text(),
                 QStringLiteral("Could not take the photo: The camera was disconnected."));
        QVERIFY(window.close());
    }

    void deviceLossDuringFinalizationKeepsResult()
    {
        CameraWindow window;
        window.show();
        window.m_recording = true;
        window.m_finalizing = true;
        QVERIFY(!window.close());

        window.updateCamera();
        window.updateMicrophone();
        Q_EMIT window.m_camera.errorOccurred(QCamera::CameraError, QStringLiteral("late error"));
        QVERIFY(window.m_recordingError.isEmpty());

        Q_EMIT window.m_recorder.recorderStateChanged(QMediaRecorder::StoppedState);
        QVERIFY(!window.m_recording);
        // The synthetic recorder has no output, so the file check decides the result.
        QCOMPARE(window.m_status->text(), QStringLiteral("The video could not be saved."));
        QTRY_VERIFY(!window.isVisible());
    }

    void deviceLossDuringRecordingIsReported()
    {
        CameraWindow window;
        window.m_recording = true;
        window.updateCamera();
        Q_EMIT window.m_recorder.recorderStateChanged(QMediaRecorder::StoppedState);
        QCOMPARE(window.m_status->text(),
                 QStringLiteral("Could not record video: The camera was disconnected."));
    }
};
QTEST_MAIN(CameraTest)
#include "cameratest.moc"
