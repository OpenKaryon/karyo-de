// SPDX-License-Identifier: GPL-3.0-or-later
#include "karyo/ui/icons.h"
#include "karyo/ui/theme.h"

#include <QFile>
#include <QResource>
#include <QHash>
#include <QIconEngine>
#include <QPainter>
#include <QRegularExpression>
#include <QSvgRenderer>
#include <QtMath>

static void initializeResources()
{
    static const bool initialized = [] {
        Q_INIT_RESOURCE(karyo_lucide);
        return true;
    }();
    Q_UNUSED(initialized);
}

namespace Karyo::Ui {

namespace {

class ThemedGlyph : public QIconEngine
{
public:
    explicit ThemedGlyph(const QString &name) : m_name(name) {}
    QIconEngine *clone() const override { return new ThemedGlyph(m_name); }
    QString key() const override { return QStringLiteral("KaryoGlyph"); }
    QString iconName() override { return QStringLiteral("karyo:") + m_name; }
    void paint(QPainter *painter, const QRect &rect, QIcon::Mode mode, QIcon::State) override
    {
        const auto color = mode == QIcon::Disabled ? alpha(Theme::current().text, 45) : Theme::current().text;
        const int size = qMin(rect.width(), rect.height());
        const qreal dpr = painter->device() ? painter->device()->devicePixelRatioF() : 1;
        painter->drawPixmap(rect.x() + (rect.width() - size) / 2, rect.y() + (rect.height() - size) / 2,
                            icon(m_name, size, color, dpr));
    }
    QPixmap pixmap(const QSize &size, QIcon::Mode mode, QIcon::State state) override
    {
        QPixmap result(size);
        result.fill(Qt::transparent);
        QPainter painter(&result);
        paint(&painter, QRect(QPoint(), size), mode, state);
        return result;
    }

private:
    QString m_name;
};

QString resourcePath(const QString &name)
{
    initializeResources();
    return QStringLiteral(":/karyo/icons/lucide/%1.svg").arg(name);
}

const QByteArray &source(const QString &name)
{
    static QHash<QString, QByteArray> sources;
    auto it = sources.find(name);
    if (it == sources.end()) {
        QFile file(resourcePath(name));
        it = sources.insert(name, file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray());
    }
    return it.value();
}

} // namespace

bool hasIcon(const QString &name) { return !source(name).isEmpty(); }

QIcon themedIcon(const QString &name) { return QIcon(new ThemedGlyph(name)); }

QPixmap icon(const QString &name, int size, const QColor &color, qreal devicePixelRatio,
             qreal strokeWidth)
{
    static QHash<QString, QPixmap> cache;
    const QString key = QStringLiteral("%1/%2/%3/%4/%5")
                            .arg(name)
                            .arg(size)
                            .arg(color.name(QColor::HexArgb))
                            .arg(devicePixelRatio)
                            .arg(strokeWidth);
    if (auto it = cache.constFind(key); it != cache.constEnd())
        return it.value();

    QByteArray svg = source(name);
    if (svg.isEmpty())
        return {};
    svg.replace("currentColor", color.name(QColor::HexRgb).toLatin1());
    static const QRegularExpression stroke(QStringLiteral("stroke-width=\"[^\"]*\""));
    svg = QString::fromUtf8(svg)
              .replace(stroke, QStringLiteral("stroke-width=\"%1\"").arg(strokeWidth))
              .toUtf8();
    if (color.alpha() != 255)
        svg.replace("<svg ", QByteArray("<svg opacity=\"") + QByteArray::number(color.alphaF())
                                 + "\" ");

    const int pixels = qCeil(size * devicePixelRatio);
    QPixmap pixmap(pixels, pixels);
    pixmap.fill(Qt::transparent);
    QSvgRenderer renderer(svg);
    QPainter painter(&pixmap);
    painter.setRenderHint(QPainter::Antialiasing);
    renderer.render(&painter, QRectF(0, 0, pixels, pixels));
    painter.end();
    pixmap.setDevicePixelRatio(devicePixelRatio);
    cache.insert(key, pixmap);
    return pixmap;
}

} // namespace Karyo::Ui
