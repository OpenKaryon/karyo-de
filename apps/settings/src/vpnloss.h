// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include "desktopsettings.h"
#include <functional>

class QWidget;
class ProfileControl;

QWidget *createVpnLossRow(QWidget *parent, ProfileControl *control, const QString &login,
    std::function<Karyo::Accounts::DesktopSettings()> readSettings);
