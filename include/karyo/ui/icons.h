// SPDX-License-Identifier: GPL-3.0-or-later
// Lucide glyphs from the design's icon set, tinted like CSS currentColor.
#pragma once

#include <QColor>
#include <QIcon>
#include <QPixmap>
#include <QString>

namespace Karyo::Ui {

// Default stroke width of the Karyo system (Organic: 2.75).
constexpr qreal IconStroke = 2.75;

bool hasIcon(const QString &name);
// A lazily painted glyph. Safe to hand to filesystem models: no pixmap or
// theme access occurs until the GUI renders it, and retained icons follow theme.
QIcon themedIcon(const QString &name);
// size is in device-independent pixels; the pixmap carries devicePixelRatio.
QPixmap icon(const QString &name, int size, const QColor &color, qreal devicePixelRatio = 1.0,
             qreal strokeWidth = IconStroke);

} // namespace Karyo::Ui
