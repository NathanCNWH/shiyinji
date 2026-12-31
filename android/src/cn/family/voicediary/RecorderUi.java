package cn.family.voicediary;

import android.app.Dialog;
import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.Typeface;
import android.graphics.drawable.ColorDrawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/** Widgets shared by the microphone screen, server selector and bottom navigation. */
final class RecorderUi {
    static int INK = 0xff182034, GREY = 0xff616c80, GREEN = 0xff3654ce,
            MINT = 0xffeef2ff, PAGE = 0xffffffff, WHITE = 0xffffffff, LINE = 0xffe8ebf1,
            PALE = 0xfff1f4ff, CORAL = 0xffdb5139, DANGER = 0xffaa3824;

    private RecorderUi() {}

    static int dp(Context c, int n) {
        return Math.round(n * c.getResources().getDisplayMetrics().density);
    }

    static GradientDrawable round(Context c, int color, int radius) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(color);
        d.setCornerRadius(dp(c, radius));
        return d;
    }

    static LinearLayout column(Context c) {
        LinearLayout box = new LinearLayout(c);
        box.setOrientation(LinearLayout.VERTICAL);
        return box;
    }

    static LinearLayout row(Context c) {
        LinearLayout box = new LinearLayout(c);
        box.setOrientation(LinearLayout.HORIZONTAL);
        box.setGravity(Gravity.CENTER_VERTICAL);
        return box;
    }

    static <T extends View> T add(LinearLayout parent, T child, int margin) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(-1, -2);
        p.topMargin = dp(parent.getContext(), margin);
        parent.addView(child, p);
        return child;
    }

    static TextView text(Context c, String title, int size, int color, boolean bold) {
        TextView v = new TextView(c);
        v.setText(title);
        v.setTextSize(TypedValue.COMPLEX_UNIT_SP, size);
        v.setTextColor(color);
        if (bold) v.setTypeface(Typeface.DEFAULT_BOLD);
        v.setLineSpacing(dp(c, 2), 1);
        return v;
    }

    static TextView center(Context c, String title, int size, int color, boolean bold) {
        TextView v = text(c, title, size, color, bold);
        v.setGravity(Gravity.CENTER);
        return v;
    }

    static Button button(Context c, String title, int fill, int color, View.OnClickListener action) {
        Button v = new Button(c);
        v.setText(title);
        v.setTextSize(15);
        v.setAllCaps(false);
        v.setTextColor(color);
        v.setMinHeight(dp(c, 48));
        v.setPadding(dp(c, 12), dp(c, 9), dp(c, 12), dp(c, 9));
        v.setBackground(new RippleDrawable(ColorStateList.valueOf(0x223654ce),
                round(c, fill, 15), null));
        v.setElevation(0);
        v.setStateListAnimator(null);
        v.setOnClickListener(action);
        return v;
    }

    static final class Sheet extends Dialog {
        final LinearLayout box;
        Sheet(Context context, String title) {
            super(context, android.R.style.Theme_Material_Light_Dialog_NoActionBar);
            ScrollView scroll = new ScrollView(context);
            scroll.setBackground(round(context, PAGE, 24));
            box = column(context);
            int padding = dp(context, 21);
            box.setPadding(padding, padding, padding, padding);
            scroll.addView(box);
            add(box, text(context, title, 21, INK, true), 0);
            setContentView(scroll);
            Window w = getWindow();
            w.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
            w.setGravity(Gravity.BOTTOM);
            w.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
            w.setLayout(WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.WRAP_CONTENT);
        }

        TextView explain(String label) {
            return add(box, text(getContext(), label, 14, GREY, false), 10);
        }

        Button action(String label, int fill, int ink, View.OnClickListener tap) {
            return add(box, button(getContext(), label, fill, ink, tap), 11);
        }
    }

    static final class Symbol extends View {
        static final int MIC = 2, CLOUD = 4, RIGHT = 5, DOT = 6;
        private final int shape;
        private final Paint pen = new Paint(Paint.ANTI_ALIAS_FLAG);
        private final Path path = new Path();
        private int color = GREEN;
        private int size = 24;
        private boolean recording;

        Symbol(Context c, int shape) {
            super(c);
            this.shape = shape;
            setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
            pen.setStrokeWidth(1.9f);
            pen.setStrokeCap(Paint.Cap.ROUND);
            pen.setStrokeJoin(Paint.Join.ROUND);
        }

        Symbol tint(int value) { color = value; invalidate(); return this; }
        Symbol size(int value) { size = value; return this; }
        void recording(boolean value) {
            if (value != recording) { recording = value; invalidate(); }
        }

        @Override protected void onDraw(Canvas canvas) {
            canvas.save();
            canvas.translate(getWidth()/2f, getHeight()/2f);
            float scale = Math.min(dp(getContext(), size), Math.min(getWidth(), getHeight())) / 24f;
            canvas.scale(scale, scale);
            canvas.translate(-12,-12);
            pen.setColor(color);
            pen.setStyle(Paint.Style.STROKE);
            path.reset();
            switch (shape) {
                case 0:
                    path.moveTo(10,3);
                    path.cubicTo(11,8,12,9.5f,17,10.5f);
                    path.cubicTo(12,11.5f,11,13,10,18);
                    path.cubicTo(9,13,8,11.5f,3,10.5f);
                    path.cubicTo(8,9.5f,9,8,10,3);
                    path.close();
                    canvas.drawPath(path,pen);
                    canvas.drawLine(19,2,19,7,pen);
                    canvas.drawLine(16.5f,4.5f,21.5f,4.5f,pen);
                    canvas.drawLine(18,15,18,21,pen);
                    canvas.drawLine(15,18,21,18,pen);
                    break;
                case 1:
                    canvas.drawLine(3,5,20,5,pen);
                    canvas.drawLine(3,12,11,12,pen);
                    canvas.drawLine(3,19,10,19,pen);
                    canvas.drawLine(14,11,14,19,pen);
                    canvas.drawLine(18,9,18,21,pen);
                    canvas.drawLine(22,12,22,18,pen);
                    break;
                case MIC:
                    canvas.drawRoundRect(9,2,15,15,3,3,pen);
                    canvas.drawArc(5,5,19,19,0,180,false,pen);
                    canvas.drawLine(12,19,12,22,pen);
                    canvas.drawLine(9,22,15,22,pen);
                    if (recording) {
                        pen.setStyle(Paint.Style.FILL);
                        pen.setColor(CORAL);
                        canvas.drawCircle(23,3,3,pen);
                    }
                    break;
                case 3:
                    for (int i=0;i<8;i++) {
                        double a=i*Math.PI/4;
                        for (int j=-1;j<=1;j++) {
                            double rad=a+j*.18;
                            float r=j==0?10.3f:8.3f;
                            float x=12+r*(float)Math.cos(rad), y=12+r*(float)Math.sin(rad);
                            if (i==0 && j==-1) path.moveTo(x,y);
                            else path.lineTo(x,y);
                        }
                    }
                    path.close();
                    canvas.drawPath(path,pen);
                    canvas.drawCircle(12,12,3.3f,pen);
                    break;
                case CLOUD:
                    path.moveTo(6.5f,18.5f);
                    path.cubicTo(1,18.5f,.4f,11,5,9.4f);
                    path.cubicTo(7,1.5f,17,2.5f,18.6f,9.4f);
                    path.cubicTo(24,10,23,18.5f,17.5f,18.5f);
                    path.close();
                    path.moveTo(9,12.7f); path.lineTo(11,14.7f); path.lineTo(15,10.7f);
                    canvas.drawPath(path,pen);
                    break;
                case RIGHT:
                    canvas.drawLine(9,6,15,12,pen);
                    canvas.drawLine(15,12,9,18,pen);
                    break;
                case DOT:
                    pen.setStyle(Paint.Style.FILL);
                    canvas.drawCircle(12,12,11,pen);
                    break;
            }
            canvas.restore();
        }
    }
}
