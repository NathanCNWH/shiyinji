package cn.family.voicediary;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Typeface;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import static cn.family.voicediary.RecorderUi.*;

/** Single native shell. Navigation changes the content view, never the microphone service. */
public class MainActivity extends Activity {
    MobileApi api;
    DiaryUpdater updater;
    DiaryPages pages;
    DiarySettings settings;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final LinearLayout[] tabs = new LinearLayout[4];
    private final Symbol[] icons = new Symbol[4];
    private final TextView[] labels = new TextView[4];
    private final String[] titles = {"高光", "记录", "录音", "设置"};
    private FrameLayout container;
    private RecorderPage recorder;
    private ServerSheet servers;
    private ServerBook observed;
    private int selected = -1;
    private boolean resumed;

    @Override protected void onCreate(Bundle saved) {
        boolean night=Transport.pref(this).getBoolean("diary-night",false);
        setTheme(night?android.R.style.Theme_Material_NoActionBar:R.style.DiaryTheme);
        super.onCreate(saved);
        DiaryWidgets.appearance(night);
        getWindow().setStatusBarColor(PAGE);
        getWindow().setNavigationBarColor(PAGE);
        api = new MobileApi(this);
        updater = new DiaryUpdater(this);
        settings = new DiarySettings(this);
        pages = new DiaryPages(this);
        recorder = new RecorderPage(this);
        servers = new ServerSheet(this);
        observed = ServerBook.current(this);

        LinearLayout shell = column(this);
        shell.setBackgroundColor(PAGE);
        shell.setOnApplyWindowInsetsListener((v, i) -> {
            v.setPadding(i.getSystemWindowInsetLeft(), i.getSystemWindowInsetTop(),
                    i.getSystemWindowInsetRight(), i.getSystemWindowInsetBottom());
            return i;
        });
        getWindow().getDecorView().setSystemUiVisibility(night?0:View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR
                | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        container = new FrameLayout(this);
        shell.addView(container, new LinearLayout.LayoutParams(-1, 0, 1));
        View border = new View(this);
        border.setBackgroundColor(LINE);
        shell.addView(border, -1, dp(this, 1));
        shell.addView(navigation(), -1, -2);
        setContentView(shell);
        Transport.kick(this, false);
        boolean paired = !Transport.token(this).isEmpty();
        int initial = saved == null ? 0 : saved.getInt("tab", 0);
        tab(paired ? (fromRecorder(getIntent()) ? 2 : initial) : 3);
        if (!paired && saved == null) shell.post(this::pairServer);
    }

    private LinearLayout navigation() {
        LinearLayout nav = row(this);
        nav.setPadding(dp(this, 4), dp(this, 3), dp(this, 4), dp(this, 3));
        nav.setBackgroundColor(WHITE);
        for (int i = 0; i < tabs.length; i++) {
            final int index = i;
            LinearLayout item = tabs[i] = column(this);
            item.setGravity(Gravity.CENTER);
            item.setMinimumHeight(dp(this, 52));
            item.setContentDescription(titles[i]);
            item.setFocusable(true);
            item.setOnClickListener(v -> tab(index));
            Symbol icon = icons[i] = new Symbol(this, i).size(21);
            item.addView(icon, dp(this, 52), dp(this, 29));
            TextView label = labels[i] = text(this, titles[i], 12, GREY, true);
            label.setGravity(Gravity.CENTER);
            add(item, label, 2);
            nav.addView(item, new LinearLayout.LayoutParams(0, -2, 1));
        }
        return nav;
    }

    void tab(int index) {
        if (index < 0 || index >= tabs.length || isFinishing() || isDestroyed()) return;
        pages.hide();
        settings.hide();
        api.stop();
        recorder.hide();
        selected = index;
        container.removeAllViews();
        View view;
        if (index == 2) view = recorder.show();
        else if (index == 3) view = settings.show();
        else if (!Transport.token(this).isEmpty()) view = pages.show(index);
        else {
            LinearLayout empty = column(this);
            empty.setGravity(Gravity.CENTER);
            int margin = dp(this, 28);
            empty.setPadding(margin, margin, margin, margin);
            add(empty, center(this, "先连接日记服务器", 21, INK, true), 0);
            add(empty, center(this, "配对后可以在这里查看家庭日记。", 14, GREY, false), 8);
            add(empty, button(this, "去设置", GREEN, WHITE, v -> tab(3)), 20);
            view = empty;
        }
        container.addView(view, new FrameLayout.LayoutParams(-1, -1));
        for (int i = 0; i < tabs.length; i++) {
            boolean current = index == i;
            int tint = current ? GREEN : GREY;
            tabs[i].setSelected(current);
            icons[i].setBackground(round(this, current ? MINT : 0x00000000, 20));
            icons[i].tint(tint);
            labels[i].setTextColor(tint);
            labels[i].setTypeface(Typeface.DEFAULT_BOLD);
        }
        refresh();
    }

    void pairServer() {
        if (isFinishing() || isDestroyed()) return;
        api.stop();
        servers.show();
    }

    void showQueue() {
        if (isFinishing() || isDestroyed()) return;
        recorder.showQueue();
        refresh();
    }

    void serverChanged() {
        if (isFinishing() || isDestroyed() || !resumed) return;
        observed = ServerBook.current(this);
        updater.reset();
        api.reset();
        pages.reset();
        settings.reset();
        tab(0);
    }

    void notice(String message) {
        if (!isFinishing() && !isDestroyed()) Toast.makeText(this, message, Toast.LENGTH_SHORT).show();
    }

    private void refresh() {
        ui.removeCallbacks(tick);
        if (resumed && !isFinishing() && !isDestroyed()) ui.post(tick);
    }

    private final Runnable tick = new Runnable() {
        @Override public void run() {
            // A pairing completed while this activity was being recreated.
            if (!Transport.switching && !servers.applying && observed != ServerBook.current(MainActivity.this)) {
                serverChanged();
                return;
            }
            icons[2].recording(RecorderService.running && !RecorderService.paused);
            recorder.refresh();
            ui.postDelayed(this, selected == 2 && RecorderService.running ? 250 : 1000);
        }
    };

    private boolean fromRecorder(Intent intent) {
        return intent != null && intent.getBooleanExtra("showRecorder", false);
    }

    @Override protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (fromRecorder(intent)) tab(2);
    }

    @Override protected void onSaveInstanceState(Bundle state) {
        state.putInt("tab", selected);
        super.onSaveInstanceState(state);
    }

    @Override public void onBackPressed() {
        if (pages.back() || settings.back()) return;
        super.onBackPressed();
    }

    @Override public void onRequestPermissionsResult(int request, String[] names, int[] result) {
        super.onRequestPermissionsResult(request, names, result);
        recorder.permissionResult(request, result);
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        if (!Transport.switching && !servers.applying && observed != ServerBook.current(this))
            serverChanged();
        pages.onResume();
        settings.onResume();
        recorder.onResume();
        refresh();
    }

    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (focused && resumed && updater != null) updater.resume();
    }

    @Override protected void onPause() {
        resumed = false;
        ui.removeCallbacks(tick);
        super.onPause();
    }

    @Override protected void onStop() {
        pages.onStop();
        settings.onStop();
        api.stop();
        super.onStop();
    }

    @Override protected void onDestroy() {
        ui.removeCallbacks(tick);
        servers.close();
        recorder.hide();
        pages.hide();
        settings.hide();
        updater.close();
        api.close();
        super.onDestroy();
    }
}
