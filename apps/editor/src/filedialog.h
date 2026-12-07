// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <QFileDialog>

// Qt owns navigation, filename handling and overwrite confirmation. Presentation
// uses the same style, compact body type and file tiles as Karyo Files.
class EditorFileDialog : public QFileDialog
{
public:
    EditorFileDialog(QWidget *parent, const QString &title, const QString &path, AcceptMode mode);
};
