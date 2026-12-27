import os
import sys
import json
import subprocess
import tkinter as tk
from tkinter import ttk, messagebox
import ctypes
from pathlib import Path


class ModManager:
    """MODS 模组管理器：扫描、识别、启用/禁用模组文件。"""

    DISABLED_SUFFIX = ".disabled"
    MOD_EXTENSIONS = (".dll", ".modcomponent")

    FILTER_ALL = "全部"
    FILTER_ENABLED = "已启用"
    FILTER_DISABLED = "已禁用"

    COLOR_ENABLED = "#299447"
    COLOR_DISABLED = "#D18A28"

    def __init__(self, root, mods_path, information):
        """
        information 可以是：
        - 已解析的 dict（扫描时不会重新读取文件）
        - information.json 的路径（每次扫描都会重新读取，修改后无需重启）
        """

        self.root = root
        self.mods_path = mods_path
        self.information = information

        self.root.title("TLD模组管理器")
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        x = (screen_width - 900) // 2
        y = (screen_height - 680) // 2
        self.root.geometry(f"{900}x{680}+{x}+{y}")
        self.root.minsize(700, 480)

        # 扫描结果缓存
        self.recognized = {}  # {模组名: [文件名, ...]}
        self.unrecognized = []  # [文件名, ...]

        # 界面缓存
        self.items = []  # 当前可见的文件行
        self.groups = []  # 当前可见的分组标题
        self.selected = set()  # 已勾选的文件名（跨筛选/重绘保持）

        self.search_var = tk.StringVar(master=self.root)
        self.filter_var = tk.StringVar(master=self.root, value=self.FILTER_ALL)

        self.setup_ui()

        # 搜索 / 筛选变化时只重绘，不重新扫描磁盘
        self.search_var.trace_add("write", lambda *_: self.render())
        self.filter_var.trace_add("write", lambda *_: self.render())

        self.scan_mods()

    # ==================== 界面布局 ====================

    def setup_ui(self):

        # 顶部工具栏
        toolbar = ttk.Frame(self.root, padding=10)
        toolbar.pack(fill="x")

        ttk.Label(
            toolbar, text="MODS 模组管理器", font=("Microsoft YaHei", 15, "bold")
        ).pack(side="left")

        ttk.Button(toolbar, text="重新扫描", command=self.scan_mods).pack(side="right")

        ttk.Button(toolbar, text="打开目录", command=self.open_mods_folder).pack(
            side="right", padx=6
        )

        # 搜索 / 筛选栏
        filter_bar = ttk.Frame(self.root, padding=(10, 0, 10, 8))
        filter_bar.pack(fill="x")

        ttk.Label(filter_bar, text="搜索：").pack(side="left")

        search_entry = ttk.Entry(filter_bar, textvariable=self.search_var, width=32)
        search_entry.pack(side="left", padx=(0, 6))

        ttk.Button(
            filter_bar, text="清除", width=6, command=lambda: self.search_var.set("")
        ).pack(side="left")

        ttk.Label(filter_bar, text="   状态：").pack(side="left")

        ttk.Combobox(
            filter_bar,
            textvariable=self.filter_var,
            values=(self.FILTER_ALL, self.FILTER_ENABLED, self.FILTER_DISABLED),
            state="readonly",
            width=8,
        ).pack(side="left")

        # 主列表区域
        panel = ttk.LabelFrame(self.root, text="模组文件列表", padding=10)
        panel.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        # 底部操作栏（先 pack，保证窗口缩小时按钮不会被挤掉）
        buttons = ttk.Frame(panel)
        buttons.pack(fill="x", side="bottom", pady=(10, 0))

        ttk.Button(buttons, text="全选", command=lambda: self.select_all(True)).pack(
            side="left", padx=2
        )

        ttk.Button(buttons, text="全不选", command=lambda: self.select_all(False)).pack(
            side="left", padx=2
        )

        ttk.Button(buttons, text="反选", command=self.invert_selection).pack(
            side="left", padx=2
        )

        self.selected_label = ttk.Label(buttons, text="已选：0")
        self.selected_label.pack(side="left", padx=12)

        ttk.Button(buttons, text="禁用选中", command=self.disable).pack(
            side="right", padx=2
        )

        ttk.Button(buttons, text="启用选中", command=self.restore).pack(
            side="right", padx=2
        )

        # 可滚动列表
        container = ttk.Frame(panel)
        container.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(container, highlightthickness=0)

        scrollbar = ttk.Scrollbar(
            container, orient="vertical", command=self.canvas.yview
        )

        self.list_frame = ttk.Frame(self.canvas)

        self.window = self.canvas.create_window(
            (0, 0), window=self.list_frame, anchor="nw"
        )

        self.list_frame.bind(
            "<Configure>",
            lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )

        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfigure(self.window, width=e.width),
        )

        self.canvas.configure(yscrollcommand=scrollbar.set)

        self.canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        # 鼠标滚轮：仅在鼠标位于列表区域时生效，避免影响其他控件
        container.bind("<Enter>", self.bind_mousewheel)
        container.bind("<Leave>", self.unbind_mousewheel)

        # 底部状态栏
        self.status = ttk.Label(
            self.root, text="等待扫描", relief="sunken", anchor="w", padding=6
        )
        self.status.pack(fill="x", side="bottom")

    # ==================== 文件状态识别 ====================

    def is_disabled(self, filename):
        """判断文件是否处于禁用状态。"""

        return filename.lower().endswith(self.DISABLED_SUFFIX)

    def get_original_name(self, filename):
        """获取文件原始名称，移除禁用后缀。"""

        if self.is_disabled(filename):
            return filename[: -len(self.DISABLED_SUFFIX)]

        return filename

    def is_mod_file(self, filename):
        """判断是否为有效的模组文件。"""

        return self.get_original_name(filename).lower().endswith(self.MOD_EXTENSIONS)

    # ==================== 数据加载 ====================

    def load_information(self):
        """读取 information 数据；若传入的是路径则每次重新读取。"""

        source = self.information

        if isinstance(source, (str, os.PathLike)):

            if not os.path.isfile(source):
                raise FileNotFoundError(f"未找到 information.json：\n{source}")

            try:
                with open(source, "r", encoding="utf-8-sig") as f:
                    data = json.load(f)
            except json.JSONDecodeError as e:
                raise ValueError(f"information.json 格式错误：\n{e}")
        else:
            data = source

        if not isinstance(data, dict):
            raise ValueError("information 必须是 JSON 字典对象")

        return data

    # ==================== 扫描与识别 ====================

    def scan_mods(self):
        """扫描启用和禁用状态的模组文件，并按 JSON 信息分组。"""

        try:
            if not os.path.isdir(self.mods_path):
                raise FileNotFoundError(f"未找到 MODS 根目录：\n{self.mods_path}")

            information = self.load_information()

            # 以“原始文件名(小写)”为键，保留实际文件名
            mods_files = {}

            for name in os.listdir(self.mods_path):

                full_path = os.path.join(self.mods_path, name)

                if not os.path.isfile(full_path):
                    continue

                if not self.is_mod_file(name):
                    continue

                key = self.get_original_name(name).lower()
                mods_files.setdefault(key, []).append(name)

            recognized = {}

            # 根据 JSON 数据匹配模组
            for mod_id, data in information.items():

                if not isinstance(data, dict):
                    continue

                details = data.get("details", {})
                files = data.get("files", [])

                if not isinstance(details, dict):
                    details = {}

                if not isinstance(files, list):
                    continue

                mod_name = str(details.get("name") or mod_id)

                matched = set()

                for path in files:

                    if not isinstance(path, str):
                        continue

                    # 兼容 Windows / Unix 两种路径分隔符
                    filename = path.replace("\\", "/").split("/")[-1]
                    key = self.get_original_name(filename).lower()

                    if key in mods_files:
                        matched.update(mods_files[key])

                if matched:
                    recognized.setdefault(mod_name, set()).update(matched)

            recognized_files = {name for files in recognized.values() for name in files}

            unrecognized = sorted(
                (
                    name
                    for files in mods_files.values()
                    for name in files
                    if name not in recognized_files
                ),
                key=str.lower,
            )

            self.recognized = {
                mod: sorted(files, key=str.lower)
                for mod, files in sorted(
                    recognized.items(), key=lambda item: item[0].lower()
                )
            }
            self.unrecognized = unrecognized

            # 清理已不存在的勾选项
            existing = {name for files in mods_files.values() for name in files}
            self.selected &= existing

            self.render()

        except Exception as e:

            self.recognized = {}
            self.unrecognized = []
            self.selected.clear()
            self.render(update_status=False)

            self.status.config(text="扫描失败，列表已清空")

            messagebox.showerror("扫描失败", str(e), parent=self.root)

    # ==================== 列表渲染 ====================

    def clear_list(self):
        """清空界面缓存。"""

        for widget in self.list_frame.winfo_children():
            widget.destroy()

        self.items.clear()
        self.groups.clear()

    def passes_filter(self, filename, mod, keyword):
        """判断文件是否通过当前搜索与状态筛选。"""

        disabled = self.is_disabled(filename)
        mode = self.filter_var.get()

        if mode == self.FILTER_ENABLED and disabled:
            return False

        if mode == self.FILTER_DISABLED and not disabled:
            return False

        if keyword:
            haystack = filename.lower()
            if mod:
                haystack += " " + mod.lower()
            if keyword not in haystack:
                return False

        return True

    def render(self, update_status=True):
        """根据缓存数据与筛选条件重绘列表。"""

        self.clear_list()

        keyword = self.search_var.get().strip().lower()

        for mod, files in self.recognized.items():

            visible = [f for f in files if self.passes_filter(f, mod, keyword)]

            if not visible:
                continue

            self.add_group(mod, visible)

            for filename in visible:
                self.add_file(filename, mod)

        visible = [f for f in self.unrecognized if self.passes_filter(f, None, keyword)]

        if visible:

            self.add_group(None, visible)

            for filename in visible:
                self.add_file(filename, None)

        if not self.items:
            ttk.Label(
                self.list_frame, text="（没有符合条件的文件）", foreground="#888888"
            ).pack(pady=30)

        self.refresh_group_vars()
        self.update_selected_label()

        if update_status:
            self.update_status()

        self.canvas.yview_moveto(0)

    def add_group(self, mod, files):
        """添加模组分组标题（带整组勾选框）。"""

        title = mod if mod is not None else "未识别的文件"

        var = tk.BooleanVar(master=self.root, value=False)

        group = {"mod": mod, "files": list(files), "var": var}

        widget = ttk.Checkbutton(
            self.list_frame,
            text=f"【{title}】  ({len(files)})",
            variable=var,
            command=lambda g=group: self.on_group_toggle(g),
        )

        widget.pack(anchor="w", pady=(10, 4))

        group["widget"] = widget
        self.groups.append(group)

    def add_file(self, filename, mod=None):
        """添加文件复选框和状态标签。"""

        var = tk.BooleanVar(master=self.root, value=filename in self.selected)

        disabled = self.is_disabled(filename)

        row = ttk.Frame(self.list_frame)
        row.pack(fill="x", padx=(28, 12), pady=2)

        widget = ttk.Checkbutton(
            row,
            text=filename,
            variable=var,
            command=lambda f=filename, v=var: self.set_selected(f, v.get()),
        )
        widget.pack(side="left", anchor="w")

        if disabled:
            state_text = "已禁用"
            state_color = self.COLOR_DISABLED
        else:
            state_text = "已启用"
            state_color = self.COLOR_ENABLED

        state_label = ttk.Label(
            row, text=state_text, foreground=state_color, font=("Microsoft YaHei", 9)
        )
        state_label.pack(side="right", padx=10)

        self.items.append(
            {
                "var": var,
                "mod": mod,
                "file": filename,
                "disabled": disabled,
                "widget": widget,
                "row": row,
                "state_label": state_label,
            }
        )

    # ==================== 勾选逻辑 ====================

    def set_selected(self, filename, value):
        """设置某个文件的勾选状态，并同步同名文件的所有显示行。"""

        if value:
            self.selected.add(filename)
        else:
            self.selected.discard(filename)

        # 同一个文件可能同时出现在多个模组分组中，保持一致
        for item in self.items:
            if item["file"] == filename and item["var"].get() != value:
                item["var"].set(value)

        self.refresh_group_vars()
        self.update_selected_label()

    def on_group_toggle(self, group):
        """点击分组标题：整组勾选 / 取消。"""

        value = group["var"].get()

        for filename in group["files"]:
            self.set_selected(filename, value)

    def refresh_group_vars(self):
        """根据文件勾选状态刷新分组勾选框。"""

        for group in self.groups:
            group["var"].set(
                bool(group["files"]) and all(f in self.selected for f in group["files"])
            )

    def visible_files(self):
        """当前可见的文件名（去重，保持顺序）。"""

        return list(dict.fromkeys(item["file"] for item in self.items))

    def select_all(self, value):
        """对当前可见文件全选或取消全选。"""

        for filename in self.visible_files():
            if value:
                self.selected.add(filename)
            else:
                self.selected.discard(filename)

        self.sync_vars()

    def invert_selection(self):
        """对当前可见文件反选。"""

        for filename in self.visible_files():
            if filename in self.selected:
                self.selected.discard(filename)
            else:
                self.selected.add(filename)

        self.sync_vars()

    def sync_vars(self):
        """把 selected 集合同步到所有界面变量。"""

        for item in self.items:
            item["var"].set(item["file"] in self.selected)

        self.refresh_group_vars()
        self.update_selected_label()

    def update_selected_label(self):
        visible = set(self.visible_files())
        count = len(self.selected & visible)
        self.selected_label.config(text=f"已选：{count}")

    # ==================== 文件操作 ====================

    def disable(self):
        """禁用选中的模组文件。"""

        self.change_mod_state(disable=True)

    def restore(self):
        """恢复选中的模组文件。"""

        self.change_mod_state(disable=False)

    def change_mod_state(self, disable):
        """
        统一处理禁用和恢复操作。

        禁用：example.dll          -> example.dll.disabled
        恢复：example.dll.disabled -> example.dll
        """

        action = "禁用" if disable else "启用"

        # 只处理当前可见且被勾选的文件（同名文件只处理一次）
        selected = [f for f in self.visible_files() if f in self.selected]

        if not selected:
            messagebox.showinfo(
                "提示", "请先勾选需要操作的模组文件。", parent=self.root
            )
            return

        targets = [f for f in selected if self.is_disabled(f) != disable]

        if not targets:
            messagebox.showinfo(
                "提示", f"选中的文件均已处于目标状态，无需{action}。", parent=self.root
            )
            return

        success = []
        failed = []
        skipped = []

        for old_name in targets:

            if disable:
                new_name = old_name + self.DISABLED_SUFFIX
            else:
                new_name = self.get_original_name(old_name)

            old_path = os.path.join(self.mods_path, old_name)
            new_path = os.path.join(self.mods_path, new_name)

            try:
                if not os.path.isfile(old_path):
                    failed.append(f"{old_name}：源文件不存在")
                    continue

                # 防止覆盖已有文件
                if os.path.exists(new_path):
                    skipped.append(f"{old_name}：目标文件 {new_name} 已存在")
                    continue

                os.rename(old_path, new_path)

                success.append(f"{old_name} -> {new_name}")

                # 文件名已变化，旧名称不再保留勾选
                self.selected.discard(old_name)

            except OSError as e:
                failed.append(f"{old_name}：{e}")

        # 重新扫描，刷新 UI
        self.scan_mods()

        # 输出操作日志
        print(f"\n========== {action}结果 ==========")

        for result in success:
            print(f"[成功] {result}")

        for result in skipped:
            print(f"[跳过] {result}")

        for result in failed:
            print(f"[失败] {result}")

        print(f"成功：{len(success)}")
        print(f"跳过：{len(skipped)}")
        print(f"失败：{len(failed)}")
        print("================================\n")

        # 更新状态栏（放在扫描之后，避免被覆盖）
        self.status.config(
            text=(
                f"{action}完成 | "
                f"成功：{len(success)} 个 | "
                f"跳过：{len(skipped)} 个 | "
                f"失败：{len(failed)} 个"
            )
        )

        # 有异常时弹窗提示
        if failed or skipped:

            details = []

            if skipped:
                details.append("以下文件因目标已存在而跳过：\n" + "\n".join(skipped))

            if failed:
                details.append("以下文件操作失败：\n" + "\n".join(failed))

            messagebox.showwarning(
                f"{action}结果",
                f"成功：{len(success)} 个\n"
                f"跳过：{len(skipped)} 个\n"
                f"失败：{len(failed)} 个\n\n" + "\n\n".join(details),
                parent=self.root,
            )

    def open_mods_folder(self):
        """用系统文件管理器打开 MODS 目录。"""

        if not os.path.isdir(self.mods_path):
            messagebox.showerror(
                "错误", f"未找到 MODS 根目录：\n{self.mods_path}", parent=self.root
            )
            return

        try:
            if sys.platform.startswith("win"):
                os.startfile(self.mods_path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", self.mods_path])
            else:
                subprocess.Popen(["xdg-open", self.mods_path])
        except Exception as e:
            messagebox.showerror("打开失败", str(e), parent=self.root)

    # ==================== 辅助功能 ====================

    def update_status(self):
        """更新当前显示的文件数量统计。"""

        # 同名文件可能在多个分组中出现，统计时按文件名去重
        unique = {}
        for item in self.items:
            unique[item["file"]] = item

        total = len(unique)

        recognized = sum(1 for item in unique.values() if item["mod"] is not None)

        disabled = sum(1 for item in unique.values() if item["disabled"])

        self.status.config(
            text=(
                f"显示：{total} 个 | "
                f"已启用：{total - disabled} 个 | "
                f"已禁用：{disabled} 个 | "
                f"已识别：{recognized} 个 | "
                f"未识别：{total - recognized} 个"
            )
        )

    # ==================== 鼠标滚轮 ====================

    def bind_mousewheel(self, _event=None):
        self.canvas.bind_all("<MouseWheel>", self.on_mousewheel)
        self.canvas.bind_all("<Button-4>", self.on_mousewheel)  # Linux 上滚
        self.canvas.bind_all("<Button-5>", self.on_mousewheel)  # Linux 下滚

    def unbind_mousewheel(self, _event=None):
        self.canvas.unbind_all("<MouseWheel>")
        self.canvas.unbind_all("<Button-4>")
        self.canvas.unbind_all("<Button-5>")

    def on_mousewheel(self, event):
        """鼠标滚轮控制列表；内容不足一屏时不滚动。"""

        bbox = self.canvas.bbox("all")

        if bbox and (bbox[3] - bbox[1]) <= self.canvas.winfo_height():
            return

        if getattr(event, "num", None) == 4:
            step = -1
        elif getattr(event, "num", None) == 5:
            step = 1
        elif sys.platform == "darwin":
            step = -event.delta
        else:
            step = -int(event.delta / 120)

        if step:
            self.canvas.yview_scroll(step, "units")


def trash(path):
    """将文件或目录移动到 Windows 回收站，成功返回 True。"""
    if not os.path.exists(path):
        raise FileNotFoundError(path)

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", ctypes.c_void_p),
            ("wFunc", ctypes.c_uint),
            ("pFrom", ctypes.c_wchar_p),
            ("pTo", ctypes.c_wchar_p),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", ctypes.c_int),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", ctypes.c_wchar_p),
        ]

    op = SHFILEOPSTRUCTW(
        None, 3, os.path.abspath(path) + "\0", None, 0x40 | 0x10, 0, None, None
    )

    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))

    if result != 0 or op.fAnyOperationsAborted:
        raise OSError(f"移动到回收站失败，错误代码：{result}")

    return True


def get_information_data():
    file_path = Path(__file__).parent / "Plugins" / "information_lite.json"
    if not file_path.exists():
        return {}
    try:
        with open(str(file_path), "r", encoding="utf-8") as f:
            data = json.loads(f.read())
    except Exception as e:
        print("错误","get_information_data", str(e))
        data = {}
    output = {}
    for key in data:
        output[key] = {
            "details": {"name": key},
            "files": data[key],
        }
    return output
