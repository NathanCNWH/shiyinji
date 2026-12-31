package cn.family.voicediary;

import android.Manifest;
import android.app.NotificationManager;
import android.app.TimePickerDialog;
import android.widget.Switch;
import java.time.ZoneId;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.os.Build;
import android.os.SystemClock;
import android.provider.Settings;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Locale;

import static cn.family.voicediary.RecorderUi.*;

/** Recording is owned by RecorderService, not by a page or dialog. */
final class RecorderPage {
    private static final int ACCESS = 33;
    private static final DateTimeFormatter DATE = DateTimeFormatter.ofPattern("MM 月 dd 日  HH:mm:ss",
            Locale.CHINA).withZone(ZoneOffset.ofHours(8));
    private final MainActivity a;
    private boolean visible;
    private boolean starting;
    private long requestTick;
    private TextView state, clock, action, hint, syncTitle, syncLabel, host;
    private Symbol dot, glyph;
    private View square;
    private FrameLayout capture, face;
    private Wave wave;
    private Sheet decision, queue;
    private TextView queueTitle, recent, progress;
    private Button retry;
    private boolean wasActive, wasPaused;
    private TextView scheduleLabel,scheduleHint;
    private String shownSchedule="",shownChange="";
    private PauseEditor pauseEditor;

    RecorderPage(MainActivity activity) { a = activity; }
    private int px(int n) { return dp(a, n); }

    View show() {
        visible = true;
        LinearLayout page = column(a);
        page.setBackgroundColor(PAGE);
        LinearLayout header = row(a);
        header.setPadding(px(20), px(7), px(18), px(7));
        header.setMinimumHeight(px(65));
        header.addView(text(a, "录音", 24, INK, true), new LinearLayout.LayoutParams(0, -2, 1));
        host = text(a, "", 14, GREEN, false);
        host.setMinHeight(px(48));
        host.setGravity(Gravity.CENTER);
        host.setFocusable(true);
        host.setOnClickListener(v -> a.pairServer());
        header.addView(host, -2, -2);
        page.addView(header, -1, -2);

        ScrollView area = new ScrollView(a);
        area.setFillViewport(true);
        page.addView(area, new LinearLayout.LayoutParams(-1, 0, 1));
        LinearLayout content = column(a);
        content.setPadding(px(20), px(16), px(20), px(21));
        content.setGravity(Gravity.CENTER_HORIZONTAL);
        area.addView(content);

        LinearLayout live = row(a);
        live.setGravity(Gravity.CENTER);
        dot = new Symbol(a, Symbol.DOT);
        live.addView(dot, px(10), px(10));
        state = center(a, "", 16, INK, true);
        state.setPadding(px(7), 0, 0, 0);
        live.addView(state);
        add(content, live, 4);

        clock = center(a, "00:00:00", 60, INK, false);
        clock.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        clock.setLetterSpacing(-0.03f);
        clock.setFontFeatureSettings("tnum");
        clock.setIncludeFontPadding(false);
        clock.setAutoSizeTextTypeUniformWithConfiguration(28,60,1,TypedValue.COMPLEX_UNIT_SP);
        add(content, clock, 10);
        LinearLayout label = row(a);
        label.setGravity(Gravity.CENTER);
        label.addView(new Symbol(a, Symbol.MIC).size(18), px(18), px(18));
        label.addView(text(a, "  常规麦克风", 15, GREY, false));
        add(content, label, 8);

        wave = new Wave(a);
        boolean compact = a.getResources().getConfiguration().screenHeightDp <= 755;
        content.addView(wave, new LinearLayout.LayoutParams(-1, px(compact ? 100 : 132), 1));

        int outer = compact ? 96 : 108;
        capture = new FrameLayout(a);
        face = new FrameLayout(a);
        capture.addView(face, new FrameLayout.LayoutParams(px(outer-18),px(outer-18),Gravity.CENTER));
        glyph = new Symbol(a, Symbol.MIC).size(36).tint(WHITE);
        face.addView(glyph, new FrameLayout.LayoutParams(px(40),px(40),Gravity.CENTER));
        square = new View(a);
        square.setBackground(round(a, WHITE, 6));
        face.addView(square, new FrameLayout.LayoutParams(px(29),px(29),Gravity.CENTER));
        capture.setFocusable(true);
        capture.setOnClickListener(v -> ask());
        content.addView(capture, px(outer), px(outer));
        action = add(content, center(a,"",16,INK,true), 12);
        hint = add(content,center(a,"",13,GREY,false), 5);
        content.addView(new View(a), new LinearLayout.LayoutParams(1,px(21),.45f));

        LinearLayout timing=row(a);
        timing.setPadding(px(16),px(11),px(12),px(11));
        timing.setBackground(round(a,PALE,15));
        LinearLayout labels=column(a);
        add(labels,text(a,"定时暂停",16,INK,true),0);
        scheduleLabel=add(labels,text(a,"",13,GREY,false),3);
        timing.addView(labels,new LinearLayout.LayoutParams(0,-2,1));
        scheduleHint=text(a,"",13,GREEN,false);
        scheduleHint.setMaxWidth(px(133));
        timing.addView(scheduleHint,-2,-2);
        timing.addView(new Symbol(a,Symbol.RIGHT),px(20),px(23));
        timing.setFocusable(true);
        timing.setOnClickListener(v->{if(pauseEditor==null){pauseEditor=new PauseEditor();pauseEditor.sheet.show();}});
        add(content,timing,0);
        shownSchedule="";shownChange="";

        LinearLayout status = row(a);
        status.setPadding(px(16),px(12),px(12),px(12));
        status.setBackground(round(a, PALE, 15));
        status.setMinimumHeight(px(75));
        status.addView(new Symbol(a, Symbol.CLOUD).size(27), px(27), px(27));
        LinearLayout info = column(a);
        info.setPadding(px(12),0,px(6),0);
        syncTitle = add(info,text(a,"",15,INK,true),0);
        syncLabel = add(info,text(a,"",13,GREY,false),2);
        status.addView(info,new LinearLayout.LayoutParams(0,-2,1));
        status.addView(new Symbol(a, Symbol.RIGHT), px(21), px(21));
        status.setOnClickListener(v -> a.showQueue());
        status.setFocusable(true);
        add(content, status, 10);

        wasActive = !RecorderService.running;
        refresh();
        return page;
    }

    void hide() {
        visible = false;
        if(pauseEditor!=null)pauseEditor.sheet.dismiss();
        if (decision != null) decision.dismiss();
        if (queue != null) queue.dismiss();
        decision = queue = null;
    }

    void onResume(){
        if(pauseEditor!=null)pauseEditor.permissionState();
        RecorderService.recheckIfRunning(a);
    }

    private final class PauseEditor {
        final Sheet sheet = new Sheet(a,"定时暂停");
        final ArrayList<PauseSchedule.Window> ranges = new ArrayList<>();
        final Switch enabled = new Switch(a);
        final LinearLayout list;
        final TextView summary;
        TextView permission;
        Button grant;
        TimePickerDialog picker;

        PauseEditor() {
            PauseSchedule saved=RecorderService.schedule(a);
            ranges.addAll(saved.windows);
            enabled.setText("每天按时暂停"); enabled.setTextSize(16); enabled.setTextColor(INK);
            enabled.setMinHeight(px(48)); enabled.setChecked(saved.enabled);
            add(sheet.box,enabled,8);
            sheet.explain("按手机本地时间生效。暂停时保存此前有声片段并关闭麦克风，待传录音继续上传。重叠时段自动合并。");
            list=add(sheet.box,column(a),4);
            sheet.action("添加暂停时段",MINT,GREEN,v->edit(-1));
            summary=sheet.explain("");
            if(Build.VERSION.SDK_INT>=31){
                permission=sheet.explain("");
                grant=sheet.action("允许准时恢复",MINT,GREEN,v->{
                    try{
                        Intent intent=new Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM,
                                android.net.Uri.parse("package:"+a.getPackageName()));
                        a.startActivity(intent);
                    }catch(RuntimeException unavailable){
                        a.notice("请在系统设置的「闹钟和提醒」中允许拾音记使用此权限。");
                    }
                });
                permissionState();
            }
            sheet.explain("修改立即生效。手动停止、重启或系统中断后，需手动开启。");
            sheet.action("完成",GREEN,WHITE,v->sheet.dismiss());
            sheet.setOnDismissListener(d->{
                if(picker!=null)picker.dismiss();
                pauseEditor=null;
            });
            enabled.setOnCheckedChangeListener((v,on)->commit());
            draw(saved);
        }
        void permissionState(){
            if(permission==null)return;
            boolean allowed=RecorderService.precise(a);
            permission.setText(allowed?"闹钟和提醒已允许，已启用准时恢复。":
                    "闹钟和提醒尚未允许。锁屏或省电时恢复收音可能延迟，不影响普通录音。可选择开启该权限。");
            grant.setVisibility(allowed?View.GONE:View.VISIBLE);
        }
        void draw(PauseSchedule plan) {
            list.removeAllViews();
            enabled.setEnabled(!ranges.isEmpty());
            for(int i=0;i<ranges.size();i++){
                int index=i;
                LinearLayout bar=add(list,row(a),7);
                Button times=button(a,ranges.get(i).label(),PALE,INK,v->edit(index));
                times.setContentDescription("修改暂停时段，"+ranges.get(i).label());
                bar.addView(times,new LinearLayout.LayoutParams(0,-2,1));
                bar.addView(button(a,"移除",WHITE,DANGER,v->{
                    ranges.remove(index);
                    if(ranges.isEmpty()&&enabled.isChecked())enabled.setChecked(false);
                    else commit();
                }),-2,-2);
            }
            summary.setTextColor(plan.fullDay()?DANGER:GREY);
            summary.setText(plan.fullDay()?"这些时段覆盖全天，常驻收音会一直暂停。":
                    plan.enabled?(RecorderService.running?plan.at(System.currentTimeMillis(),ZoneId.systemDefault()).transition:
                    "已启用，开启常驻收音后生效。"):ranges.isEmpty()?"请先添加时段。":"定时暂停已关闭。");
        }
        void commit() {
            PauseSchedule plan=new PauseSchedule(enabled.isChecked(),ranges);
            Transport.pref(a).edit().putString(PauseSchedule.KEY,plan.encode()).apply();
            draw(plan);refresh();
        }
        void choose(String title,int value,java.util.function.IntConsumer accepted){
            picker=new TimePickerDialog(a,(v,h,m)->{
                if(sheet.isShowing())accepted.accept(h*60+m);
            },value/60,value%60,true);
            picker.setTitle(title);picker.show();
        }
        void edit(int index){
            PauseSchedule.Window old=index<0?null:ranges.get(index);
            choose("开始暂停",old==null?23*60:old.start,from->
                choose("恢复收音 · "+PauseSchedule.clock(from)+" 开始暂停",old==null?7*60:old.end,to->{
                    if(from==to){a.notice("开始和结束时间不能相同");return;}
                    PauseSchedule.Window item=new PauseSchedule.Window(from,to);
                    if(index<0)ranges.add(item);else ranges.set(index,item);
                    if(ranges.size()==1&&index<0&&!enabled.isChecked())enabled.setChecked(true);
                    else commit();
                }));
        }
    }

    private void refreshSchedule() {
        String saved=Transport.pref(a).getString(PauseSchedule.KEY,PauseSchedule.DEFAULT);
        String next=RecorderService.nextChange();
        if(saved.equals(shownSchedule)&&next.equals(shownChange))return;
        shownSchedule=saved;shownChange=next;
        PauseSchedule plan=PauseSchedule.decode(saved);
        String info=!plan.enabled?"已关闭":plan.fullDay()?"全天暂停":plan.windows.get(0).label()
                +(plan.windows.size()>1?" 等 "+plan.windows.size()+" 个时段":"");
        scheduleLabel.setText(info);
        scheduleHint.setText(next.isEmpty()?"按手机本地时间":next);
    }

    private void ask() {
        if (Transport.switching || RecorderService.ending) return;
        if (Transport.token(a).isEmpty()) {
            a.tab(3);
            a.pairServer();
            return;
        }
        final boolean stop = RecorderService.running;
        Sheet dialog = decision = new Sheet(a, stop ? "停止常驻收音？" : "开始常驻收音？");
        dialog.explain(stop ? "当前有声片段会保存并上传。下次需要手动重新开始收音。"
                : "请先征得在场人的同意。锁屏时麦克风也会运行，有声音时保存片段并上传至当前服务器。"
                + "可随时从录音页或常驻通知停止。");
        if (!stop) {
            dialog.explain(Transport.host(a));
            PauseSchedule.Phase phase=RecorderService.schedule(a).at(System.currentTimeMillis(),ZoneId.systemDefault());
            if(!phase.transition.isEmpty())dialog.explain(
                    (phase.paused?"现在处于暂停时段，开启后麦克风保持关闭。":"定时暂停已开启。")+phase.transition);
        }
        dialog.action(stop ? "停止并保存" : "确认开始", stop ? DANGER : GREEN, WHITE, v -> {
            dialog.dismiss();
            if (stop != RecorderService.running) return;
            if (!stop) requestPermissions();
            else {
                try {
                    a.startService(new Intent(a,RecorderService.class).setAction(RecorderService.STOP));
                } catch (RuntimeException e) {
                    a.notice("请从常驻通知停止收音");
                }
            }
        });
        dialog.action(stop && !RecorderService.paused ? "继续收音" : "取消", WHITE, GREY, v -> dialog.dismiss());
        dialog.show();
    }

    private void requestPermissions() {
        ArrayList<String> needs = new ArrayList<>();
        if (a.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED)
            needs.add(Manifest.permission.RECORD_AUDIO);
        if (Build.VERSION.SDK_INT >= 33 &&
                a.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED)
            needs.add(Manifest.permission.POST_NOTIFICATIONS);
        if (needs.isEmpty()) begin();
        else a.requestPermissions(needs.toArray(new String[0]), ACCESS);
    }

    void permissionResult(int code, int[] result) {
        if (code != ACCESS || !visible || result.length == 0) return;
        for (int granted : result) {
            if (granted != PackageManager.PERMISSION_GRANTED) {
                a.notice("需要麦克风和通知权限，尚未开始收音");
                return;
            }
        }
        begin();
    }

    private void begin() {
        if (!visible || Transport.switching || RecorderService.running || Transport.token(a).isEmpty()) return;
        if (!a.getSystemService(NotificationManager.class).areNotificationsEnabled()) {
            Sheet disabled = decision = new Sheet(a, "请先开启通知");
            disabled.explain("常驻通知会显示麦克风状态，并提供停止按钮。开启通知后再开始收音。");
            disabled.action("去开启", GREEN, WHITE, v -> {
                disabled.dismiss();
                try {
                    a.startActivity(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                            .putExtra(Settings.EXTRA_APP_PACKAGE, a.getPackageName()));
                } catch (RuntimeException e) { a.notice("请在系统设置中允许拾音记发送通知"); }
            });
            disabled.show();
            return;
        }
        a.api.stop();
        try {
            requestTick = SystemClock.elapsedRealtime();
            starting = true;
            a.startForegroundService(new Intent(a, RecorderService.class).setAction(RecorderService.START));
        } catch (RuntimeException e) {
            starting = false;
            a.notice("无法开启麦克风，请检查录音权限后重试");
        }
        refresh();
    }

    private String summary(long now) {
        int pending = Transport.backlog;
        long count = Transport.uploadedToday(a, now);
        String total = count > 0 ? "今日已上传 " + count + " 段 · " : "";
        return total + "待传 " + pending + " 段" +
                (Transport.held > 0 ? " · 另有 " + Transport.held + " 段保留" : "");
    }

    void showQueue() {
        if (queue != null && queue.isShowing()) return;
        Sheet dialog = queue = new Sheet(a, "上传记录");
        queueTitle = dialog.explain("");
        progress = dialog.explain("");
        recent = dialog.explain("");
        retry = dialog.action("立即重试上传", GREEN, WHITE, v -> {
            Transport.kick(a, true);
            a.notice("已请求补传当前服务器的录音");
        });
        dialog.action("去设置", MINT, GREEN, v -> {
            dialog.dismiss();
            a.tab(3);
        });
        dialog.action("完成", WHITE, GREY, v -> dialog.dismiss());
        dialog.setOnDismissListener(d -> { if (queue == d) queue = null; });
        refreshQueue(System.currentTimeMillis());
        dialog.show();
    }

    private void refreshQueue(long now) {
        String address = Transport.host(a);
        queueTitle.setText((address.isEmpty() ? "未配对" : address) + "\n" + summary(now));
        StringBuilder details = new StringBuilder();
        if (Transport.busy) details.append("正在上传…");
        else if (!Transport.note.isEmpty()) details.append(Transport.note);
        if (!Transport.statusError.isEmpty()) details.append("\n").append(Transport.statusError);
        if (Transport.backlog > 0 && Transport.retryAt > now) {
            details.append("\n下次重试 ").append(DATE.format(Instant.ofEpochMilli(Transport.retryAt)));
        }
        if (Transport.held > 0) details.append("\n其他服务器的录音会保留在手机，切回对应地址后再补传。");
        if (Transport.backlog > 0) details.append("\n网络恢复后会自动补传，收到确认才会清理手机上的副本。");
        String message = details.toString().trim();
        progress.setText(message);
        progress.setVisibility(message.isEmpty() ? View.GONE : View.VISIBLE);
        StringBuilder log = new StringBuilder();
        for (int i=0;i<3;i++) {
            long sent = Transport.uploadedAt(a, i);
            if (sent > 0) log.append(DATE.format(Instant.ofEpochMilli(sent))).append("  ·  已上传\n");
        }
        recent.setText(log.length() == 0 ? "暂无本机上传记录" : log.toString().trim());
        retry.setVisibility(Transport.backlog == 0 ? View.GONE : View.VISIBLE);
        retry.setEnabled(!Transport.busy && !Transport.switching);
    }

    void refresh() {
        long now = System.currentTimeMillis();
        if (queue != null && queue.isShowing()) refreshQueue(now);
        if (!visible) return;
        boolean active = RecorderService.running;
        boolean paused=active&&RecorderService.paused;
        refreshSchedule();
        if (active || SystemClock.elapsedRealtime()-requestTick > 3500 || !RecorderService.problem.isEmpty())
            starting = false;
        String target = Transport.host(a);
        String problem = RecorderService.problem;
        boolean missing = target.isEmpty();
        if (active != wasActive || paused != wasPaused) {
            wasActive = active;wasPaused=paused;
            capture.setBackground(round(a,active ? 0xfffaebe5 : MINT, 60));
            face.setBackground(round(a,active ? CORAL : GREEN, 60));
            square.setVisibility(active ? View.VISIBLE : View.GONE);
            glyph.setVisibility(active ? View.GONE : View.VISIBLE);
            dot.tint(paused ? GREEN : active ? CORAL : 0xff8793aa);
            wave.reset();
        }
        host.setText(missing ? "连接服务器" : target.replace("http://",""));
        state.setText(RecorderService.ending ? "正在保存…" : starting ? "正在开启…" :
                (paused ? "定时暂停中" : active ? "常驻收音中" : "收音已停止"));
        long elapsed = RecorderService.elapsed()/1000;
        clock.setText(String.format(Locale.ROOT,"%02d:%02d:%02d", elapsed/3600,elapsed/60%60, elapsed%60));
        wave.update(active&&!paused);
        action.setText(paused ? "停止常驻收音" : active ? "停止并保存" : missing ? "配对服务器" : "开始常驻收音");
        capture.setContentDescription(action.getText());
        capture.setEnabled(!RecorderService.ending && !starting && !Transport.switching);
        capture.setAlpha(capture.isEnabled() ? 1f : .55f);
        boolean interrupted = !active && Transport.pref(a).getBoolean("interrupted",false);
        hint.setTextColor(!problem.isEmpty() || interrupted ? DANGER : GREY);
        hint.setText(!problem.isEmpty() ? problem : interrupted ? "上次录音被打断，请手动重新开启"
                : paused ? "麦克风已关闭，待传录音继续上传"
                : active ? (RecorderService.writing ? "正在保存声音，锁屏可继续收音" : "有声音时才保存，锁屏可继续收音")
                : "开始前请先征得在场人的同意");
        syncTitle.setText(missing ? "等待配对" : Transport.busy ? "正在上传" : Transport.backlog > 0
                ? "有录音等待补传" : Transport.held > 0 ? "其他服务器有保留录音"
                : !Transport.statusError.isEmpty() ? "服务器状态异常" :
                Transport.uploadedAt(a, 0)>0 ? "已全部上传" : "当前没有待传录音");
        syncLabel.setText(summary(now));
    }

    private static final class Wave extends View {
        private final int[] levels = new int[71];
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
        private long last;

        Wave(MainActivity a) { super(a); }
        void reset() {
            Arrays.fill(levels, 0);
            last = -1;
            invalidate();
        }
        void update(boolean active) {
            long sequence = RecorderService.levelSequence;
            if (!active || sequence == last) return;
            last = sequence;
            System.arraycopy(levels, 1, levels, 0, levels.length-1);
            levels[levels.length-1] = RecorderService.level;
            invalidate();
        }
        @Override protected void onDraw(Canvas canvas) {
            float step = getWidth()/(float)levels.length;
            float half = getHeight()/2f;
            float minimum = dp(getContext(),2);
            for (int i=0; i<levels.length; i++) {
                paint.setColor(i<13 || i>58 ? 0xffa9b8f7 : i<25 || i>48 ? 0xff637cdf : GREEN);
                float w = Math.min(step*.70f, dp(getContext(),4));
                float h = minimum + (half*.9f-minimum)*Math.min(100,levels[i])/100f;
                float x = (i+.5f)*step;
                canvas.drawRoundRect(x-w/2,half-h,x+w/2,half+h,w/2,w/2,paint);
            }
        }
    }
}
