import {CloudUpload as CloudUploadIcon, Print as PrintIcon,} from "@mui/icons-material";
import {
    Alert,
    Box,
    Button,
    CircularProgress,
    Container,
    Paper,
    Slider,
    Snackbar,
    Tab,
    Tabs,
    TextField,
    Typography,
} from "@mui/material";
import axios from "axios";
import {useState} from "react";

const API_BASE = "http://localhost:8000";
const TWITCH_CHANNEL = "TheCatPrinter";

function App() {
    const [tab, setTab] = useState(0);
    const [text, setText] = useState("");
    const [file, setFile] = useState<File | null>(null);
    const [contrast, setContrast] = useState(1);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState<string | null>(null);
    const [success, setSuccess] = useState(false);
    const [successMessage, setSuccessMessage] = useState("");

    const printerName = "MX10";

    const handlePrintText = async () => {
        setLoading(true);
        setError(null);
        try {
            const response = await axios.post(`${API_BASE}/print/text`, {
                text,
                name: printerName,
                contrast,
            });
            setSuccessMessage(`Success! Pos: #${response.data.queue_position}`);
            setSuccess(true);
        } catch (err: any) {
            setError(err.response?.data?.detail || "Failed to print text");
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
            const response = await axios.post(`${API_BASE}/print/image`, formData);
            setSuccessMessage(`Success! Pos: #${response.data.queue_position}`);
            setSuccess(true);
        } catch (err: any) {
            setError(err.response?.data?.detail || "Failed to print image");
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
                    src={`https://player.twitch.tv/?channel=${TWITCH_CHANNEL}&parent=localhost&parent=127.0.0.1&muted=true`}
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
                                {loading ? "Printing..." : "Print Text"}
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
                                {loading ? "Printing..." : "Print Image"}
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

            <Snackbar
                open={success}
                autoHideDuration={4000}
                onClose={() => setSuccess(false)}
                message={successMessage}
            />
        </Container>
    );
}

export default App;
