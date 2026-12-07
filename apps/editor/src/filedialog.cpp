// SPDX-License-Identifier: GPL-3.0-or-later
#include "filedialog.h"

#include "filetypes.h"
#include <karyo/ui/icons.h>
#include <karyo/ui/paint.h>
#include <karyo/ui/style.h>
#include <karyo/ui/theme.h>

#include <QAbstractItemView>
#include <QFileSystemModel>
#include <QHash>
#include <QPainter>
#include <QStandardPaths>
#include <QStyledItemDelegate>

namespace Ui = Karyo::Ui;

namespace {
class FileDelegate : public QStyledItemDelegate
{
public:
    using QStyledItemDelegate::QStyledItemDelegate;

protected:
    void initStyleOption(QStyleOptionViewItem *option, const QModelIndex &index) const override
    {
        QStyledItemDelegate::initStyleOption(option, index);
        if (index.column() != 0)
            return;
        const QString path = index.data(QFileSystemModel::FilePathRole).toString();
        if (path.isEmpty())
            return;
        const FileType type = FileType::of(QFileInfo(path));
        const qreal dpr = option->widget ? option->widget->devicePixelRatioF() : 1;
        const QString key = type.glyph + type.tile.name(QColor::HexArgb) + type.ink.name(QColor::HexArgb)
                            + QString::number(dpr);
        if (!m_icons.contains(key)) {
            if (m_icons.size() >= 512)
                m_icons.clear();
            // Delegates paint on the GUI thread. QFileSystemModel's icon
            // provider also runs on its gatherer thread, so never paint there.
            QPixmap tile(qRound(26 * dpr), qRound(26 * dpr));
            tile.setDevicePixelRatio(dpr);
            tile.fill(Qt::transparent);
            QPainter painter(&tile);
            painter.setRenderHint(QPainter::Antialiasing);
            Ui::fillRounded(painter, QRectF(0, 0, 26, 26), 6, type.tile);
            painter.drawPixmap(5, 5, Ui::icon(type.glyph, 16, type.ink, dpr));
            painter.end();
            m_icons.insert(key, QIcon(tile));
        }
        option->icon = m_icons.value(key);
    }

private:
    mutable QHash<QString, QIcon> m_icons;
};
}

EditorFileDialog::EditorFileDialog(QWidget *parent, const QString &title, const QString &path, AcceptMode mode)
    : QFileDialog(parent, title)
{
    setOption(QFileDialog::DontUseNativeDialog);
    setAcceptMode(mode);
    setFileMode(mode == AcceptSave ? AnyFile : ExistingFiles);
    setViewMode(Detail);
    setFont(Ui::bodyFont(13));
    setPalette(Ui::palette());
    auto *style = new Ui::KaryoStyle;
    style->setParent(this);
    setStyle(style);
    setItemDelegate(new FileDelegate(this));
    for (QWidget *child : findChildren<QWidget *>())
        child->setStyle(style);
    for (auto *view : findChildren<QAbstractItemView *>())
        view->setIconSize(QSize(26, 26));
    QList<QUrl> places{QUrl::fromLocalFile(QDir::homePath())};
    for (auto location : {QStandardPaths::DesktopLocation, QStandardPaths::DocumentsLocation,
                          QStandardPaths::DownloadLocation}) {
        const QString directory = QStandardPaths::writableLocation(location);
        const QUrl url = QUrl::fromLocalFile(directory);
        if (QDir(directory).exists() && !places.contains(url))
            places.append(url);
    }
    places.append(QUrl::fromLocalFile(QStringLiteral("/")));
    setSidebarUrls(places);
    if (mode == AcceptSave) {
        setDirectory(QFileInfo(path).absolutePath());
        selectFile(QFileInfo(path).fileName());
    } else {
        setDirectory(path);
    }
    resize(880, 560);
}
