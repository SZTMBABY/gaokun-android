#
#	This file is part of the OrangeFox Recovery Project
# 	Copyright (C) 2020-2026 The OrangeFox Recovery Project
#
#	OrangeFox is free software: you can redistribute it and/or modify
#	it under the terms of the GNU General Public License as published by
#	the Free Software Foundation, either version 3 of the License, or
#	any later version.
#
#	OrangeFox is distributed in the hope that it will be useful,
#	but WITHOUT ANY WARRANTY; without even the implied warranty of
#	MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#	GNU General Public License for more details.
#
# 	This software is released under GPL version 3 or any later version.
#	See <http://www.gnu.org/licenses/>.
#
# 	Please maintain this if you use this script or any part of it
#
FDEVICE="gaokun3"

fox_get_target_device() {
local chkdev=$(echo "$BASH_SOURCE" | grep -w \"$FDEVICE\")
   if [ -n "$chkdev" ]; then
      FOX_BUILD_DEVICE="$FDEVICE"
   else
      chkdev=$(set | grep BASH_ARGV | grep -w \"$FDEVICE\")
      [ -n "$chkdev" ] && FOX_BUILD_DEVICE="$FDEVICE"
   fi
}

if [ -z "$1" -a -z "$FOX_BUILD_DEVICE" ]; then
   fox_get_target_device
fi

if [ "$1" = "$FDEVICE" -o "$FOX_BUILD_DEVICE" = "$FDEVICE" ]; then

	# 本机是真 Virtual A/B（launch.mk 已置 ro.virtual_ab.enabled=true），
	# 设这个语义正确。代价是 orangefox.mk 会连带 FOX_VANILLA_BUILD —— 关掉
	# OrangeFox 自带的 MIUI 类处理与 OTA 菜单，对一台非小米设备正是想要的。
	export FOX_VIRTUAL_AB_DEVICE=1
	export FOX_AB_DEVICE=1

	#	⚠️ 不要 export FOX_USE_NANO_EDITOR=1：fox_16.0 把它当废弃项直接
	#	   $(error ... is obsolete)，nano 现在默认从源码构建；要省空间才用
	#	   FOX_EXCLUDE_NANO_EDITOR=1。同理 OF_VIRTUAL_AB_DEVICE、OF_AB_DEVICE、
	#	   OF_VANILLA_BUILD、FOX_USE_DMCTL（改名 OF_USE_DMCTL）也都是硬错误。

	export FOX_USE_BASH_SHELL=1
	export FOX_USE_SED_BINARY=1
	export FOX_USE_TAR_BINARY=1
	export FOX_ENABLE_APP_MANAGER=1

else
	# ensure that this file is not sourced by anything else
	if [ -n "$FOX_BUILD_LOG_FILE" -a -f "$FOX_BUILD_LOG_FILE" ]; then
		echo "I: This script requires bash. Not processing the $FDEVICE $(basename $0)"
		echo "I: The script is being skipped; $FDEVICE is not the target device"
	fi
fi
