package cn.family.voicediary;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.View;
import android.widget.EditText;
import android.widget.TextView;

import java.io.IOException;
import java.util.Locale;

import static cn.family.voicediary.RecorderUi.*;

/** Pairing uses Transport's immutable, verified queue snapshot for the user's choice. */
final class ServerSheet {
    private final MainActivity a;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private Sheet sheet;
    private boolean reserved;
    boolean applying;

    ServerSheet(MainActivity activity) { a = activity; }

    private Sheet open(String title) {
        if (sheet != null) {
            sheet.setOnDismissListener(null);
            sheet.dismiss();
        }
        sheet = new Sheet(a, title);
        sheet.setOnDismissListener(dialog -> {
            if (dialog == sheet && !applying) {
                sheet = null;
                abandon();
            }
        });
        return sheet;
    }

    private void abandon() {
        if (reserved && !applying) {
            reserved = false;
            Transport.release();
        }
    }

    void close() {
        abandon();
        if (sheet != null) sheet.dismiss();
        sheet = null;
    }

    void show() {
        if (reserved || applying || Transport.switching) {
            a.notice("正在切换服务器，请稍候");
            return;
        }
        String current = Transport.host(a);
        if (ServerBook.current(a).damaged) {
            Sheet warning = open("服务器配置无法读取");
            warning.explain("配对和录音仍保留在手机。请不要卸载应用或清空数据。");
            warning.action("知道了", GREEN, WHITE, v -> warning.dismiss());
            warning.show();
            return;
        }
        if (current.isEmpty()) {
            form("");
            return;
        }
        Sheet chooser = open("切换服务器");
        chooser.explain("当前使用");
        add(chooser.box, text(a, current, 16, INK, true), 5);
        if (RecorderService.running) {
            chooser.explain("请先停止并保存当前录音，再切换服务器。");
            chooser.action("去录音页", GREEN, WHITE, v -> {
                chooser.dismiss();
                a.tab(2);
            });
        } else {
            chooser.explain("请先接入日记所在家庭网络或私人 VPN。首次使用新地址需重新配对。切换前请先核对待传录音。");
            for (String saved : Transport.saved(a)) {
                if (!saved.equals(current)) {
                    chooser.action("切回  " + saved, MINT, GREEN, v -> prepare(saved));
                }
            }
            chooser.action("配对新服务器", GREEN, WHITE, v -> form(""));
            chooser.action("重新配对当前服务器", WHITE, GREEN, v -> form(current));
        }
        chooser.action("关闭", WHITE, GREY, v -> chooser.dismiss());
        chooser.show();
    }

    private EditText input(Sheet dialog, String title, String hint, String value) {
        add(dialog.box, text(a, title, 14, INK, true), 17);
        EditText field = new EditText(a);
        field.setSaveEnabled(false);
        field.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        field.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI
                | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        field.setSingleLine(true);
        field.setTextColor(INK);
        field.setTextSize(15);
        field.setHint(hint);
        field.setHintTextColor(GREY);
        field.setText(value);
        field.setBackground(round(a, WHITE, 12));
        field.setMinHeight(dp(a, 50));
        field.setPadding(dp(a, 12), dp(a, 8), dp(a, 12), dp(a, 8));
        return add(dialog.box, field, 5);
    }

    private void form(String address) {
        Sheet dialog = open(address.isEmpty() ? "配对新服务器" : "更新当前配对");
        dialog.explain("请用手机可达的局域网或 Tailscale 地址打开日记网页。在「连接手机」里生成配对信息，粘贴完整配对串或分开填写。");
        EditText host = input(dialog, "服务器地址", "粘贴完整配对串或内网地址", address);
        EditText pin = input(dialog, "配对码", "地址已含 # 和 8 位码时可留空", "");
        dialog.action("核对并连接", GREEN, WHITE, v -> {
            String base = host.getText().toString().trim();
            String code = pin.getText().toString().trim();
            if (base.contains("#") && !code.isEmpty()) {
                a.notice("地址已包含配对码，请清空下方的配对码");
            } else {
                prepare(base.contains("#") ? base : base + "#" + code);
            }
        });
        dialog.action("取消", WHITE, GREY, v -> dialog.cancel());
        dialog.show();
    }

    private void prepare(String input) {
        if (reserved || applying) return;
        if (!Transport.reserve()) {
            a.notice(RecorderService.running ? "请先停止并保存录音" : "正在核对，请稍候");
            return;
        }
        reserved = true;
        final Sheet origin = sheet;
        for (int i = 0; i < origin.box.getChildCount(); i++) origin.box.getChildAt(i).setEnabled(false);
        TextView progress = origin.explain(Transport.busy ? "等待当前上传完成…" : "正在核对地址与录音…");
        Context app = a.getApplicationContext();
        Transport.NET.execute(() -> {
            try {
                Transport.Change plan = Transport.preview(app, input);
                ui.post(() -> {
                    if (sheet == origin && reserved) confirm(plan);
                });
            } catch (Exception error) {
                String message = describe(error);
                ui.post(() -> {
                    if (origin != sheet) return;
                    abandon();
                    for (int i = 0; i < origin.box.getChildCount(); i++)
                        origin.box.getChildAt(i).setEnabled(true);
                    progress.setTextColor(DANGER);
                    progress.setText(message);
                    a.notice(message);
                    progress.postDelayed(() -> origin.box.removeView(progress), 6000);
                });
            }
        });
    }

    private void confirm(Transport.Change plan) {
        boolean first = plan.from.isEmpty();
        boolean same = plan.from.equals(plan.to);
        boolean pending = !same && plan.count > 0;
        Sheet dialog = open(first ? "确认配对" : same ? "更新当前配对" : "确认切换服务器");
        if (!first && !same) dialog.explain("原地址\n" + plan.from);
        dialog.explain("目标地址");
        add(dialog.box, text(a, plan.to, 16, INK, true), 4);
        if (plan.count > 0) {
            String summary = String.format(Locale.ROOT, "当前待传 %d 段，共 %.2f MiB。", plan.count,
                    plan.bytes / 1048576.0);
            dialog.explain(summary + (same ? "更新成功后继续补传到这个地址。" :
                    "只切换会把待传录音留给原地址。若原地址已停用，请确认新地址是同一台日记服务器，再选择切换并补传。"));
        }
        if (plan.resumeCount > 0) {
            dialog.explain("目标地址另有 " + plan.resumeCount + " 段待传，切回后会自动恢复上传。");
        }
        dialog.explain("请确认这是你信任的日记服务器。");
        dialog.action(pending ? "只切换，保留旧录音" : first ? "确认配对" : same ? "更新配对" : "确认切换",
                GREEN, WHITE, v -> apply(plan, false));
        if (pending) {
            dialog.action("切换并补传 " + plan.count + " 段", MINT, GREEN, v -> apply(plan, true));
        }
        dialog.action("取消", WHITE, GREY, v -> dialog.cancel());
        dialog.show();
    }

    private static String describe(Exception error) {
        return error instanceof IOException && error.getMessage() != null ? error.getMessage() :
                "连接未完成，原配置和待传录音已保留。";
    }

    private void apply(Transport.Change plan, boolean migrate) {
        if (!reserved || applying) return;
        applying = true;
        Sheet progress = open("连接服务器");
        progress.setCancelable(false);
        progress.explain("正在验证 " + plan.to + " …");
        progress.show();
        Context app = a.getApplicationContext();
        Transport.NET.execute(() -> {
            String failure = "";
            try {
                Transport.applyChange(app, plan, migrate);
            } catch (Exception e) {
                failure = describe(e);
            } finally {
                Transport.release();
            }
            final String message = failure;
            ui.post(() -> {
                reserved = false;
                applying = false;
                if (a.isFinishing() || a.isDestroyed() || sheet != progress) return;
                if (message.isEmpty()) {
                    close();
                    a.serverChanged();
                    a.notice(migrate ? "切换成功，正在补传" : "已连接 " + plan.to);
                } else {
                    Sheet failed = open("未能连接");
                    failed.explain(message).setTextColor(DANGER);
                    failed.action("重新核对", GREEN, WHITE, v -> show());
                    failed.action("关闭", WHITE, GREY, v -> failed.dismiss());
                    failed.show();
                }
            });
            if (message.isEmpty()) {
                Transport.kick(app, true);
                Transport.NET.execute(() -> Transport.pulse(app, "stopped"));
            }
        });
    }
}
