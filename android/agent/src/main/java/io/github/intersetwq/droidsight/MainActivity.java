package io.github.intersetwq.droidsight;

import android.app.Activity;
import android.os.Bundle;
import android.view.Gravity;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

public class MainActivity extends Activity {
    private TextView status;
    private TextView tapCounter;
    private int taps = 0;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_HORIZONTAL);
        root.setPadding(48, 96, 48, 48);

        status = new TextView(this);
        status.setTextSize(15);
        root.addView(status);

        tapCounter = new TextView(this);
        tapCounter.setText("taps: 0");
        tapCounter.setPadding(0, 48, 0, 24);
        root.addView(tapCounter);

        EditText input = new EditText(this);
        input.setHint("Type here");
        input.setContentDescription("test-input");
        input.setSingleLine(true);
        root.addView(
                input,
                new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT));

        Button tapButton = new Button(this);
        tapButton.setText("Tap test");
        tapButton.setOnClickListener(
                v -> {
                    taps++;
                    tapCounter.setText("taps: " + taps);
                });
        root.addView(tapButton);

        Button toastButton = new Button(this);
        toastButton.setText("Show toast");
        toastButton.setOnClickListener(
                v -> Toast.makeText(this, "DroidSight toast ok", Toast.LENGTH_SHORT).show());
        root.addView(toastButton);

        setContentView(root);
        refresh();
    }

    @Override
    protected void onResume() {
        super.onResume();
        refresh();
    }

    private void refresh() {
        boolean running = AgentService.isRunning();
        status.setText(
                running
                        ? "droidsight agent connected\nLoopback socket: droidsight"
                        : "droidsight agent not connected\nEnable \"droidsight UI agent\" in Accessibility settings or run droidsight agent install");
    }
}
