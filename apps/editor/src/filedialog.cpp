// SPDX-License-Identifier: GPL-3.0-or-later
#include "filedialog.h"

#include "filetypes.h"
#include <karyo/ui/icons.h>
#include <karyo/ui/paint.h>
#include <karyo/ui/style.h>
#include <karyo/ui/theme.h>

#include <QAbstractItemView>
#include <QFileSystemModel>
#include <QFileIconProvider>
#include <QHash>
#include <QHeaderView>
#include <QPainter>
#include <QStandardPaths>
#include <QStandardItemModel>
#include <QStyledItemDelegate>
#include <QToolButton>

namespace Ui = Karyo::Ui;

namespace {
class FileIcons : public QFileIconProvider
{
public:
    QIcon icon(IconType type) const override
    {
        switch (type) {
        case Computer:
        case Desktop: return Ui::themedIcon(QStringLiteral("monitor"));
        case Drive: return Ui::themedIcon(QStringLiteral("hard-drive"));
        case Network: return Ui::themedIcon(QStringLiteral("network"));
        case Folder: return Ui::themedIcon(QStringLiteral("folder"));
        case Trashcan: return Ui::themedIcon(QStringLiteral("trash-2"));
        default: return Ui::themedIcon(QStringLiteral("file-text"));
        }
    }
    QIcon icon(const QFileInfo &info) const override
    {
        if (info.absoluteFilePath() == QDir::rootPath())
            return icon(Drive);
        if (info.absoluteFilePath() == QDir::homePath())
            return Ui::themedIcon(QStringLiteral("house"));
        return icon(info.isDir() ? Folder : File);
    }
};

class CompactDelegate : public QStyledItemDelegate
{
public:
    using QStyledItemDelegate::QStyledItemDelegate;
    QSize sizeHint(const QStyleOptionViewItem &option, const QModelIndex &index) const override
    {
        QSize size = QStyledItemDelegate::sizeHint(option, index);
        size.setHeight(30);
        return size;
    }
};

class FileDelegate : public CompactDelegate
{
public:
    using CompactDelegate::CompactDelegate;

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
            QPixmap tile(qRound(20 * dpr), qRound(20 * dpr));
            tile.setDevicePixelRatio(dpr);
            tile.fill(Qt::transparent);
            QPainter painter(&tile);
            painter.setRenderHint(QPainter::Antialiasing);
            Ui::fillRounded(painter, QRectF(0, 0, 20, 20), 6, type.tile);
            painter.drawPixmap(QPointF(3.5, 3.5), Ui::icon(type.glyph, 13, type.ink, dpr));
            painter.end();
            m_icons.insert(key, QIcon(tile));
        }
        option->icon = m_icons.value(key);
    }

private:
    mutable QHash<QString, QIcon> m_icons;
};

class SidebarDelegate : public CompactDelegate
{
public:
    using CompactDelegate::CompactDelegate;
    QSize sizeHint(const QStyleOptionViewItem &option, const QModelIndex &index) const override
    {
        return CompactDelegate::sizeHint(option, index) + QSize(20, 0);
    }
    void paint(QPainter *painter, const QStyleOptionViewItem &option, const QModelIndex &index) const override
    {
        auto inset = option;
        inset.rect.adjust(12, 0, -8, 0);
        QStyledItemDelegate::paint(painter, inset, index);
    }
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
    // The provider outlives all dialog models. Its icons only create pixmaps
    // when painted on the GUI thread; native platform folder art is bypassed.
    static FileIcons icons;
    setIconProvider(&icons);
    setItemDelegate(new FileDelegate(this));
    for (QWidget *child : findChildren<QWidget *>())
        child->setStyle(style);
    // QFileDialog caches these icons during its base constructor, before a
    // per-dialog style is installed. Refresh them even without an app override.
    const QList<QPair<const char *, QStyle::StandardPixmap>> navigation{
        {"backButton", QStyle::SP_ArrowBack}, {"forwardButton", QStyle::SP_ArrowForward},
        {"toParentButton", QStyle::SP_FileDialogToParent}, {"newFolderButton", QStyle::SP_FileDialogNewFolder},
        {"listModeButton", QStyle::SP_FileDialogListView}, {"detailModeButton", QStyle::SP_FileDialogDetailedView}};
    for (const auto &entry : navigation) {
        if (auto *button = findChild<QToolButton *>(QString::fromLatin1(entry.first))) {
            button->setIcon(style->standardIcon(entry.second, nullptr, button));
            button->setIconSize(QSize(16, 16));
        }
    }
    for (auto *view : findChildren<QAbstractItemView *>())
        view->setIconSize(QSize(20, 20));
    if (auto *sidebar = findChild<QAbstractItemView *>(QStringLiteral("sidebar"))) {
        sidebar->setIconSize(QSize(16, 16));
        sidebar->setItemDelegate(new SidebarDelegate(sidebar));
    }
    for (auto *header : findChildren<QHeaderView *>())
        header->setFont(Ui::bodyFont(13, QFont::DemiBold));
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
    if (auto *sidebar = findChild<QAbstractItemView *>(QStringLiteral("sidebar"))) {
        // Only change the bookmark model's display text, never filesystem names.
        if (auto *model = qobject_cast<QStandardItemModel *>(sidebar->model())) {
            const auto labelHome = [this, model] {
                const auto urls = sidebarUrls();
                for (int row = 0; row < urls.size(); ++row) {
                    const auto index = model->index(row, 0);
                    if (urls.at(row).toLocalFile() == QDir::homePath()
                        && index.data().toString() != QLatin1String("Home"))
                        model->setData(index, QStringLiteral("Home"), Qt::DisplayRole);
                }
            };
            connect(model, &QAbstractItemModel::dataChanged, this, labelHome);
            connect(model, &QAbstractItemModel::rowsInserted, this, labelHome);
            connect(model, &QAbstractItemModel::modelReset, this, labelHome);
            labelHome();
        }
    }
    if (mode == AcceptSave) {
        setDirectory(QFileInfo(path).absolutePath());
        selectFile(QFileInfo(path).fileName());
    } else {
        setDirectory(path);
    }
    resize(880, 560);
}
