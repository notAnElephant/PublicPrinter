import {CloudUpload as CloudUploadIcon, Print as PrintIcon,} from "@mui/icons-material";
import {
    Alert,
    Box,
    Button,
    CircularProgress,
    Container,
    Paper,
    Slider,
    Tab,
    Tabs,
    TextField,
    Typography,
} from "@mui/material";
import axios from "axios";
import {useEffect, useState} from "react";

const api = axios.create({baseURL: import.meta.env.VITE_API_BASE_URL || "/api"});
const twitchChannel = import.meta.env.VITE_TWITCH_CHANNEL || "TheCatPrinter";
const twitchPlayer = new URL("https://player.twitch.tv/");
twitchPlayer.searchParams.set("channel", twitchChannel);
twitchPlayer.searchParams.set("parent", window.location.hostname);
twitchPlayer.searchParams.set("muted", "true");

type PrintStatus = "queued" | "sending" | "sent" | "rendered" | "failed";
type PrintJob = {job_id: string; status: PrintStatus};

const jobMessages: Record<PrintStatus, string> = {
    queued: "Latest job is queued.",
    sending: "Sending the latest job to the printer…",
    sent: "Latest job sent to the printer.",
    rendered: "Dry run complete. The latest job was rendered.",
    failed: "The latest job failed. Check the printer before trying again.",
};

function submissionError(error: unknown, fallback: string) {
    if (axios.isAxiosError<{detail?: unknown}>(error)) {
        const detail = error.response?.data?.detail;
        if (typeof detail === "string") return detail;
    }
    return fallback;
}

function App() {
    const [tab, setTab] = useState(0);
    const [text, setText] = useState("");
    const [file, setFile] = useState<File | null>(null);
    const [contrast, setContrast] = useState(1);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [job, setJob] = useState<PrintJob | null>(null);
    const [statusError, setStatusError] = useState<{jobId: string; message: string} | null>(null);

    const printerName = "MX10";
    const activeJobId = job?.status === "queued" || job?.status === "sending" ? job.job_id : null;
    const jobStatusWarning = statusError?.jobId === job?.job_id ? statusError?.message : undefined;

    useEffect(() => {
        if (!activeJobId) return;

        const jobId = activeJobId;
        const controller = new AbortController();
        let timer = window.setTimeout(pollStatus, 1000);

        async function pollStatus() {
            try {
                const {data} = await api.get<PrintJob>(`/print/jobs/${jobId}`, {
                    signal: controller.signal,
                    timeout: 5000,
                });
                if (controller.signal.aborted) return;
                setJob((current) => current?.job_id === jobId ? data : current);
                setStatusError((current) => current?.jobId === jobId ? null : current);
                if (data.status !== "queued" && data.status !== "sending") return;
            } catch (error) {
                if (controller.signal.aborted) return;
                if (axios.isAxiosError(error) && error.response?.status === 404) {
                    setStatusError({jobId, message: "Status is no longer available for the latest job."});
                    return;
                }
                setStatusError({jobId, message: "Could not check the latest job. Retrying…"});
            }
            timer = window.setTimeout(pollStatus, 1000);
        }

        return () => {
            window.clearTimeout(timer);
            controller.abort();
        };
    }, [activeJobId]);

    const handlePrintText = async () => {
        setLoading(true);
        setError(null);
        try {
            const response = await api.post<PrintJob>("/print/text", {
                text,
                name: printerName,
                contrast,
            });
            setJob(response.data);
            setStatusError(null);
        } catch (err) {
            setError(submissionError(err, "Could not queue text for printing"));
        } finally {
            setLoading(false);
        }
    };

    const handlePrintImage = async () => {
        if (!file) return;
        setLoading(true);
        setError(null);
        const formData = new FormData();
        formData.append("file", file);
        formData.append("name", printerName);
        formData.append("contrast", contrast.toString());

        try {
            const response = await api.post<PrintJob>("/print/image", formData);
            setJob(response.data);
            setStatusError(null);
        } catch (err) {
            setError(submissionError(err, "Could not queue the image for printing"));
        } finally {
            setLoading(false);
        }
    };

    return (
        <Container maxWidth="sm" sx={{mt: 4, mb: 10}}>
            <Paper
                elevation={4}
                sx={{
                    overflow: "hidden",
                    borderRadius: 2,
                    mb: 4,
                    bgcolor: "black",
                    aspectRatio: "16/9",
                }}
            >
                <iframe
                    src={twitchPlayer.href}
                    height="100%"
                    width="100%"
                    allowFullScreen
                    style={{border: "none"}}
                    title="Live Printer Feed"
                />
            </Paper>

            <Typography
                variant="h4"
                gutterBottom
                align="center"
                sx={{fontWeight: "bold", color: "primary.main"}}
            >
                Thermal Print Center
            </Typography>

            <Paper elevation={3} sx={{p: 0, borderRadius: 2, overflow: "hidden"}}>
                <Tabs
                    value={tab}
                    onChange={(_, v) => setTab(v)}
                    variant="fullWidth"
                    indicatorColor="primary"
                    textColor="primary"
                >
                    <Tab label="Print Text"/>
                    <Tab label="Print Image"/>
                </Tabs>

                <Box sx={{p: 3}}>
                    <Box sx={{mb: 3}}>
                        <Typography gutterBottom variant="body2" color="textSecondary">
                            Contrast Level
                        </Typography>
                        <Slider
                            value={contrast}
                            onChange={(_, v) => setContrast(v as number)}
                            step={1}
                            marks
                            min={0}
                            max={2}
                            valueLabelDisplay="auto"
                            valueLabelFormat={(v) => ["Light", "Medium", "Dark"][v]}
                        />
                    </Box>

                    {tab === 0 && (
                        <Box>
                            <TextField
                                label="Enter text to print"
                                multiline
                                rows={4}
                                fullWidth
                                value={text}
                                onChange={(e) => setText(e.target.value)}
                                variant="outlined"
                                placeholder="Type something here..."
                            />
                            <Button
                                variant="contained"
                                fullWidth
                                startIcon={
                                    loading ? (
                                        <CircularProgress size={20} color="inherit"/>
                                    ) : (
                                        <PrintIcon/>
                                    )
                                }
                                onClick={handlePrintText}
                                disabled={loading || !text.trim()}
                                sx={{mt: 2, py: 1.5}}
                            >
                                {loading ? "Submitting..." : "Print Text"}
                            </Button>
                        </Box>
                    )}

                    {tab === 1 && (
                        <Box textAlign="center">
                            <Box
                                sx={{
                                    border: "2px dashed",
                                    borderColor: "divider",
                                    borderRadius: 2,
                                    p: 4,
                                    mb: 2,
                                    bgcolor: "action.hover",
                                    cursor: "pointer",
                                    position: "relative",
                                }}
                                onClick={() => document.getElementById("fileInput")?.click()}
                            >
                                <input
                                    type="file"
                                    id="fileInput"
                                    hidden
                                    onChange={(e) => setFile(e.target.files?.[0] || null)}
                                    accept="image/*"
                                />
                                <CloudUploadIcon
                                    sx={{fontSize: 48, color: "text.secondary", mb: 1}}
                                />
                                <Typography variant="body1">
                                    {file ? file.name : "Click to upload image"}
                                </Typography>
                            </Box>
                            <Button
                                variant="contained"
                                fullWidth
                                startIcon={
                                    loading ? (
                                        <CircularProgress size={20} color="inherit"/>
                                    ) : (
                                        <PrintIcon/>
                                    )
                                }
                                onClick={handlePrintImage}
                                disabled={loading || !file}
                                sx={{mt: 1, py: 1.5}}
                            >
                                {loading ? "Submitting..." : "Print Image"}
                            </Button>
                        </Box>
                    )}
                </Box>
            </Paper>

            {error && (
                <Alert severity="error" sx={{mt: 2}} onClose={() => setError(null)}>
                    {error}
                </Alert>
            )}

            {job && (
                <Alert severity={jobStatusWarning ? "warning" : job.status === "failed" ? "error" : "info"} sx={{mt: 2}}>
                    {jobStatusWarning ?? jobMessages[job.status]}
                </Alert>
            )}
        </Container>
    );
}

export default App;
