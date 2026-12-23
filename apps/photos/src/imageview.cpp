// SPDX-License-Identifier: GPL-3.0-or-later
#include "imageview.h"

#include <QBuffer>
#include <QFile>
#include <QImageReader>
#include <QImageWriter>
#include <QMouseEvent>
#include <QMovie>
#include <QPainter>
#include <QSaveFile>
#include <QWheelEvent>

#include <cmath>
#include <sys/stat.h>

namespace {

// Pictures larger than this along an edge are first decoded smaller.
constexpr int PreviewEdge = 2560;

// The same JPEG with its EXIF orientation turned, so the pixels are not
// compressed again and the other metadata stays. A file without EXIF gets a
// minimal one. Empty when the EXIF has no orientation to change or is damaged.
QByteArray turnedJpeg(QByteArray jpeg, int quarterTurns)
{
    const auto number = [&jpeg](qsizetype at, int bytes, bool little) {
        quint32 value = 0;
        for (int i = 0; i < bytes; ++i)
            value = value << 8 | uchar(jpeg.at(little ? at + bytes - 1 - i : at + i));
        return value;
    };
    qsizetype at = 2;
    qsizetype insertAt = 2;
    while (at + 4 <= jpeg.size() && number(at, 1, false) == 0xff) {
        const quint32 marker = number(at + 1, 1, false);
        if (marker == 0xda) {
            // The pixels start and no EXIF came before: add an upright one.
            jpeg.insert(insertAt, QByteArray::fromHex("ffe100224578696600004d4d002a00000008"
                                                      "0001011200030000000100010000"
                                                      "00000000"));
            at = insertAt;
            continue;
        }
        const qsizetype end = at + 2 + qsizetype(number(at + 2, 2, false));
        if (end < at + 4 || end > jpeg.size())
            return {};
        if (marker == 0xe0)
            insertAt = end; // JFIF stays first.
        if (marker == 0xe1 && jpeg.mid(at + 4, 6) == QByteArray("Exif\0\0", 6)) {
            const qsizetype tiff = at + 10;
            if (tiff + 8 > end)
                return {};
            const bool little = jpeg.mid(tiff, 2) == "II";
            if ((!little && jpeg.mid(tiff, 2) != "MM") || number(tiff + 2, 2, little) != 42)
                return {};
            const qsizetype directory = tiff + qsizetype(number(tiff + 4, 4, little));
            if (directory < tiff + 8 || directory + 2 > end)
                return {};
            const int entries = int(number(directory, 2, little));
            for (int i = 0; i < entries; ++i) {
                const qsizetype entry = directory + 2 + 12 * i;
                if (entry + 12 > end)
                    return {};
                if (number(entry, 2, little) != 0x0112)
                    continue;
                // Each half is one full turn clockwise, plain and mirrored.
                const QByteArray turns("\1\6\3\10\2\7\4\5");
                const auto orientation = number(entry + 8, 2, little);
                if (number(entry + 2, 2, little) != 3 || number(entry + 4, 4, little) != 1
                    || orientation < 1 || orientation > 8)
                    return {};
                const int now = int(turns.indexOf(char(orientation)));
                jpeg[entry + (little ? 8 : 9)] = turns.at((now & 4) | ((now + quarterTurns) & 3));
                return jpeg;
            }
            return {};
        }
        at = end;
    }
    return {};
}

QImage decodedJpeg(QByteArray jpeg)
{
    QBuffer buffer(&jpeg);
    buffer.open(QIODevice::ReadOnly);
    QImageReader reader(&buffer, "jpeg");
    reader.setAutoTransform(true);
    return reader.read();
}

} // namespace

ImageView::ImageView(QWidget *parent)
    : QWidget(parent)
{
    setMouseTracking(true);
    setFocusPolicy(Qt::StrongFocus);
}

bool ImageView::open(const QString &path)
{
    delete m_movie;
    m_path = path;
    m_stamp = fileStamp();
    m_error.clear();
    m_image = QImage();
    m_rotation = 0;
    m_pan = {};
    QImageReader reader(path);
    reader.setAutoTransform(true);
    if (reader.supportsAnimation() && reader.imageCount() > 1) {
        auto *movie = new QMovie(path, QByteArray(), this);
        connect(movie, &QMovie::frameChanged, this, [this, movie] {
            m_image = movie->currentImage();
            update();
        });
        m_movie = movie;
        movie->start();
        m_image = movie->currentImage();
        m_original = m_image.size();
        m_full = true;
    } else {
        m_original = reader.size();
        // The EXIF orientation turns the size too.
        if (reader.transformation() & QImageIOHandler::TransformationRotate90)
            m_original.transpose();
        if (m_original.isValid() && qMax(m_original.width(), m_original.height()) > PreviewEdge) {
            QSize preview = reader.size();
            preview.scale(PreviewEdge, PreviewEdge, Qt::KeepAspectRatio);
            reader.setScaledSize(preview);
            m_full = false;
        } else {
            m_full = true;
        }
        m_image = reader.read();
        if (m_image.isNull()) {
            m_error = reader.errorString();
            m_original = QSize();
            fit();
            return false;
        }
        if (!m_original.isValid())
            m_original = m_image.size();
    }
    fit();
    return true;
}

QSize ImageView::turnedSize() const
{
    return m_rotation % 2 ? m_original.transposed() : m_original;
}

void ImageView::fit()
{
    const QSize size = turnedSize();
    if (size.isEmpty() || width() <= 0) {
        m_scale = 1.0;
    } else {
        // Small pictures stay at their own size, as Windows Photos shows them.
        // A view smaller than the margins must not turn the scale negative.
        const qreal sx = qreal(qMax(1, width() - 32)) / size.width();
        const qreal sy = qreal(qMax(1, height() - 32)) / size.height();
        m_scale = qMin(1.0, qMin(sx, sy));
    }
    m_fitted = true;
    m_pan = {};
    ensureResolution();
    update();
    Q_EMIT zoomChanged(m_scale);
}

void ImageView::zoomBy(qreal factor) { zoomAround(m_scale * factor, rect().center()); }

void ImageView::zoomTo(qreal scale) { zoomAround(scale, rect().center()); }

void ImageView::zoomAround(qreal scale, const QPointF &anchor)
{
    if (m_original.isEmpty())
        return;
    scale = qBound(0.02, scale, 16.0);
    // The point under the anchor stays under it.
    const QPointF center = QPointF(width(), height()) / 2 + m_pan;
    const QPointF fromCenter = (anchor - center) / m_scale;
    m_scale = scale;
    m_pan = anchor - fromCenter * m_scale - QPointF(width(), height()) / 2;
    m_fitted = false;
    clampPan();
    ensureResolution();
    update();
    Q_EMIT zoomChanged(m_scale);
}

void ImageView::ensureResolution()
{
    if (m_full || m_movie || m_image.isNull())
        return;
    // More screen pixels than decoded ones: read the whole picture now.
    if (m_scale * devicePixelRatioF() * m_original.width() > m_image.width() * 1.05) {
        // Another picture's pixels must not appear under this one's size.
        if (fileChanged())
            return;
        QImageReader reader(m_path);
        reader.setAutoTransform(true);
        const QImage full = reader.read();
        if (!full.isNull()) {
            m_image = full;
            m_full = true;
        }
    }
}

ImageView::FileStamp ImageView::fileStamp() const
{
    struct stat info {};
    if (::stat(QFile::encodeName(m_path).constData(), &info) != 0)
        return {};
    return {info.st_dev, info.st_ino, info.st_size, info.st_ctim.tv_sec, info.st_ctim.tv_nsec};
}

bool ImageView::fileChanged() const
{
    // Replacing a file can preserve both its length and modification time.
    const auto now = fileStamp();
    return !now.inode || now.device != m_stamp.device || now.inode != m_stamp.inode
        || now.size != m_stamp.size || now.changed != m_stamp.changed || now.nanos != m_stamp.nanos;
}

void ImageView::clampPan()
{
    const QSizeF shown = QSizeF(turnedSize()) * m_scale;
    const qreal maxX = qMax(0.0, (shown.width() - width()) / 2);
    const qreal maxY = qMax(0.0, (shown.height() - height()) / 2);
    m_pan.setX(qBound(-maxX, m_pan.x(), maxX));
    m_pan.setY(qBound(-maxY, m_pan.y(), maxY));
}

void ImageView::rotate(int quarterTurns)
{
    m_rotation = ((m_rotation + quarterTurns) % 4 + 4) % 4;
    fit();
}

bool ImageView::saveRotation(QString *error)
{
    if (m_rotation == 0)
        return true;
    QImageReader reader(m_path);
    reader.setAutoTransform(true);
    // Asked before reading: at the end of the file some handlers deny their format.
    const QByteArray format = reader.format();
    if (reader.imageCount() > 1) {
        *error = tr("The file holds several pictures and only one of them would be kept.");
        return false;
    }
    QImage full = reader.read();
    if (full.isNull()) {
        *error = reader.errorString();
        return false;
    }
    full = full.transformed(QTransform().rotate(90 * m_rotation), Qt::SmoothTransformation);
    QByteArray turned;
    if (format == "jpeg") {
        QFile input(m_path);
        if (input.open(QIODevice::ReadOnly))
            turned = turnedJpeg(input.readAll(), m_rotation);
        // Only used when it reads back as exactly the turned picture.
        if (!turned.isEmpty() && decodedJpeg(turned) != full)
            turned.clear();
    }
    // Checked after the last read, so what was read is what was shown.
    if (fileChanged()) {
        *error = tr("The file changed after it was opened. Open it again to turn it.");
        return false;
    }
    QSaveFile output(m_path);
    if (!output.open(QIODevice::WriteOnly)) {
        *error = output.errorString();
        return false;
    }
    if (!turned.isEmpty()) {
        if (output.write(turned) != turned.size()) {
            *error = output.errorString();
            return false;
        }
    } else {
        QImageWriter writer(&output, format);
        // For PNG quality only means less compression; WebP is lossless at 100 alone.
        if (format == "webp")
            writer.setQuality(100);
        else if (format != "png")
            writer.setQuality(95);
        if (!writer.write(full)) {
            *error = writer.errorString();
            output.cancelWriting();
            return false;
        }
    }
    if (fileChanged()) {
        *error = tr("The file changed after it was opened. Open it again to turn it.");
        return false;
    }
    if (!output.commit()) {
        *error = output.errorString();
        return false;
    }
    if (!open(m_path)) {
        *error = m_error;
        return false;
    }
    return true;
}

void ImageView::resizeEvent(QResizeEvent *)
{
    if (m_fitted)
        fit();
    else
        clampPan();
}

void ImageView::paintEvent(QPaintEvent *)
{
    QPainter painter(this);
    if (m_image.isNull())
        return;
    painter.setRenderHint(QPainter::SmoothPixmapTransform, m_scale < 2.0);
    painter.translate(QPointF(width(), height()) / 2 + m_pan);
    painter.rotate(90 * m_rotation);
    const QSizeF shown = QSizeF(m_original) * m_scale;
    painter.drawImage(QRectF(-shown.width() / 2, -shown.height() / 2, shown.width(), shown.height()), m_image);
}

void ImageView::wheelEvent(QWheelEvent *event)
{
    const qreal steps = event->angleDelta().y() / 120.0;
    if (steps == 0)
        return;
    zoomAround(m_scale * std::pow(1.15, steps), event->position());
}

void ImageView::mousePressEvent(QMouseEvent *event)
{
    if (event->button() == Qt::LeftButton) {
        m_dragging = true;
        m_dragFrom = event->position().toPoint();
        setCursor(Qt::ClosedHandCursor);
    }
}

void ImageView::mouseMoveEvent(QMouseEvent *event)
{
    if (!m_dragging)
        return;
    const QPoint now = event->position().toPoint();
    m_pan += now - m_dragFrom;
    m_dragFrom = now;
    clampPan();
    update();
}

void ImageView::mouseReleaseEvent(QMouseEvent *)
{
    m_dragging = false;
    unsetCursor();
}

void ImageView::mouseDoubleClickEvent(QMouseEvent *event)
{
    // Fitted -> one to one where clicked, and back.
    if (m_fitted)
        zoomAround(1.0, event->position());
    else
        fit();
    Q_EMIT doubleClicked();
}
