import { Inbox, Pencil, Plus, Save, Search, Trash2, Upload, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { adminApi } from '@/api/admin'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button, buttonVariants } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { cn } from '@/lib/utils'
import type { FreezeQty } from '@/types/admin'
import { showToast } from '@/utils/toast'
import {
  AdminBand,
  AdminPage,
  AdminPanel,
  AdminSummaryStrip,
  BAND_BUTTON,
  BackArrow,
  ExchangeTag,
  ROW_ICON,
  SkeletonRows,
  TABLE_INSET,
} from './AdminParts'

const EXCHANGES = ['NFO', 'BFO', 'CDS', 'MCX']

/** Dialog fields reach 44 on phones. */
const FIELD = 'max-md:h-11!'

type FreezeRowProps = {
  entry: FreezeQty
  editing: boolean
  editValue: string
  isSaving: boolean
  onEditValue: (value: string) => void
  onEdit: () => void
  onSave: () => void
  onCancel: () => void
  onDelete: () => void
}

/** One symbol's freeze quantity; while edited, the quantity becomes an input on a raised row. */
function FreezeRow({
  entry,
  editing,
  editValue,
  isSaving,
  onEditValue,
  onEdit,
  onSave,
  onCancel,
  onDelete,
}: FreezeRowProps) {
  return (
    <TableRow className={cn('md:[&>td]:py-1', editing && 'bg-raised hover:bg-raised')}>
      <TableCell className="max-md:pr-1 max-md:py-1">
        <ExchangeTag code={entry.exchange} />
      </TableCell>
      <TableCell className="truncate font-mono font-medium max-md:w-full max-md:py-1">
        {entry.symbol}
      </TableCell>
      <TableCell className="text-right font-mono max-md:py-1">
        {editing ? (
          <Input
            type="number"
            value={editValue}
            onChange={(e) => onEditValue(e.target.value)}
            className="ml-auto h-11 w-28 text-right font-mono md:h-7"
            min={1}
            aria-label={`Freeze quantity for ${entry.symbol}`}
          />
        ) : (
          entry.freeze_qty.toLocaleString()
        )}
      </TableCell>
      <TableCell className="max-md:py-1 md:pl-6">
        {editing ? (
          <div className="flex items-center md:gap-1">
            <Button
              size="icon-xs"
              variant="ghost"
              className={ROW_ICON}
              onClick={onSave}
              disabled={isSaving}
              title="Save changes"
              aria-label={`Save freeze quantity for ${entry.symbol}`}
            >
              <Save />
            </Button>
            <Button
              size="icon-xs"
              variant="ghost"
              className={ROW_ICON}
              onClick={onCancel}
              title="Cancel editing"
              aria-label={`Cancel editing ${entry.symbol}`}
            >
              <X />
            </Button>
          </div>
        ) : (
          <div className="flex items-center md:gap-1">
            <Button
              size="icon-xs"
              variant="ghost"
              className={ROW_ICON}
              onClick={onEdit}
              title="Edit freeze quantity"
              aria-label={`Edit freeze quantity for ${entry.symbol}`}
            >
              <Pencil />
            </Button>
            <Button
              size="icon-xs"
              variant="ghost"
              className={cn(ROW_ICON, 'text-loss hover:text-loss')}
              onClick={onDelete}
              title="Delete entry"
              aria-label={`Delete freeze quantity for ${entry.symbol}`}
            >
              <Trash2 />
            </Button>
          </div>
        )}
      </TableCell>
    </TableRow>
  )
}

function EmptyRow({ searching }: { searching: boolean }) {
  const Icon = searching ? Search : Inbox
  return (
    <TableRow className="hover:bg-transparent">
      <TableCell colSpan={4} className="py-12">
        <div className="flex flex-col items-center gap-3 text-center">
          <Icon aria-hidden="true" className="text-text-3 size-6" />
          <p className="text-foreground text-sm leading-5 font-medium">
            {searching ? 'No matching entries found' : 'No freeze quantities configured'}
          </p>
        </div>
      </TableCell>
    </TableRow>
  )
}

export default function FreezeQtyPage() {
  const [freezeData, setFreezeData] = useState<FreezeQty[]>([])
  const [filteredData, setFilteredData] = useState<FreezeQty[]>([])
  const [isLoading, setIsLoading] = useState(true)
  const [searchQuery, setSearchQuery] = useState('')

  // Add dialog state
  const [showAddDialog, setShowAddDialog] = useState(false)
  const [newEntry, setNewEntry] = useState({ exchange: 'NFO', symbol: '', freeze_qty: '' })
  const [isAdding, setIsAdding] = useState(false)

  // Edit state
  const [editingId, setEditingId] = useState<number | null>(null)
  const [editValue, setEditValue] = useState('')
  const [isSaving, setIsSaving] = useState(false)

  // Delete dialog state
  const [deleteEntry, setDeleteEntry] = useState<FreezeQty | null>(null)
  const [isDeleting, setIsDeleting] = useState(false)

  // Upload dialog state
  const [showUploadDialog, setShowUploadDialog] = useState(false)
  const [uploadExchange, setUploadExchange] = useState('NFO')
  const [uploadFile, setUploadFile] = useState<File | null>(null)
  const [isUploading, setIsUploading] = useState(false)

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time fetch of freeze data on mount; fetchFreezeData is recreated each render and adding it would re-run the fetch on every render
  useEffect(() => {
    fetchFreezeData()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    if (searchQuery) {
      const filtered = freezeData.filter(
        (item) =>
          item.symbol.toLowerCase().includes(searchQuery.toLowerCase()) ||
          item.exchange.toLowerCase().includes(searchQuery.toLowerCase())
      )
      setFilteredData(filtered)
    } else {
      setFilteredData(freezeData)
    }
  }, [searchQuery, freezeData])

  const fetchFreezeData = async () => {
    try {
      const data = await adminApi.getFreezeList()
      setFreezeData(data)
      setFilteredData(data)
    } catch (_error) {
      showToast.error('Failed to load freeze quantities', 'admin')
    } finally {
      setIsLoading(false)
    }
  }

  const handleAdd = async () => {
    if (!newEntry.symbol || !newEntry.freeze_qty) {
      showToast.error('Please fill in all fields', 'admin')
      return
    }

    setIsAdding(true)
    try {
      const response = await adminApi.addFreeze({
        exchange: newEntry.exchange,
        symbol: newEntry.symbol.toUpperCase(),
        freeze_qty: parseInt(newEntry.freeze_qty, 10),
      })

      if (response.status === 'success') {
        showToast.success(response.message || 'Entry added successfully', 'admin')
        setShowAddDialog(false)
        setNewEntry({ exchange: 'NFO', symbol: '', freeze_qty: '' })
        fetchFreezeData()
      } else {
        showToast.error(response.message || 'Failed to add entry', 'admin')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to add entry', 'admin')
    } finally {
      setIsAdding(false)
    }
  }

  const handleEdit = (entry: FreezeQty) => {
    setEditingId(entry.id)
    setEditValue(entry.freeze_qty.toString())
  }

  const handleSaveEdit = async (id: number) => {
    if (!editValue) {
      showToast.error('Please enter a freeze quantity', 'admin')
      return
    }

    setIsSaving(true)
    try {
      const response = await adminApi.editFreeze(id, {
        freeze_qty: parseInt(editValue, 10),
      })

      if (response.status === 'success') {
        showToast.success(response.message || 'Entry updated successfully', 'admin')
        setEditingId(null)
        fetchFreezeData()
      } else {
        showToast.error(response.message || 'Failed to update entry', 'admin')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to update entry', 'admin')
    } finally {
      setIsSaving(false)
    }
  }

  const handleDelete = async () => {
    if (!deleteEntry) return

    setIsDeleting(true)
    try {
      const response = await adminApi.deleteFreeze(deleteEntry.id)

      if (response.status === 'success') {
        showToast.success(response.message || 'Entry deleted successfully', 'admin')
        setDeleteEntry(null)
        fetchFreezeData()
      } else {
        showToast.error(response.message || 'Failed to delete entry', 'admin')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to delete entry', 'admin')
    } finally {
      setIsDeleting(false)
    }
  }

  const handleUpload = async () => {
    if (!uploadFile) {
      showToast.error('Please select a CSV file', 'admin')
      return
    }

    setIsUploading(true)
    try {
      const response = await adminApi.uploadFreezeCSV(uploadFile, uploadExchange)

      if (response.status === 'success') {
        showToast.success(response.message || 'CSV uploaded successfully', 'admin')
        setShowUploadDialog(false)
        setUploadFile(null)
        fetchFreezeData()
      } else {
        showToast.error(response.message || 'Failed to upload CSV', 'admin')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to upload CSV', 'admin')
    } finally {
      setIsUploading(false)
    }
  }

  return (
    <AdminPage
      title="Freeze Quantities"
      aria-busy={isLoading || undefined}
      // The first load blocks the page, so nothing is acted on before the data arrives.
      inert={isLoading || undefined}
    >
      <AdminBand
        back={<BackArrow />}
        description="Manage F&O freeze quantity limits for automatic order splitting"
        actions={
          <>
            <Button
              variant="outline"
              className={BAND_BUTTON}
              onClick={() => setShowUploadDialog(true)}
            >
              <Upload />
              Upload CSV
            </Button>
            <Button className={BAND_BUTTON} onClick={() => setShowAddDialog(true)}>
              <Plus />
              Add Entry
            </Button>
          </>
        }
      />

      <AdminSummaryStrip
        loading={isLoading}
        items={[
          { label: 'Total Symbols', value: freezeData.length },
          {
            label: 'NFO Symbols',
            value: freezeData.filter((f) => f.exchange === 'NFO').length,
          },
          {
            label: 'Other Exchanges',
            value: freezeData.filter((f) => f.exchange !== 'NFO').length,
          },
        ]}
      />

      <AdminPanel
        title="Freeze Quantity List"
        meta={isLoading ? null : `${filteredData.length} entries total`}
        actions={
          <div className="relative w-full md:w-[280px]">
            <Search
              aria-hidden="true"
              className="text-text-3 pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2"
            />
            <Input
              placeholder="Search by symbol or exchange..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="h-11 pl-8 md:h-7 md:text-xs"
            />
          </div>
        }
        stackActions
        className="md:flex-1"
      >
        <Table className={cn('md:table-fixed', TABLE_INSET)}>
          <TableHeader className="max-md:sr-only">
            <TableRow className="hover:bg-transparent">
              <TableHead className="w-22 xl:w-24">Exchange</TableHead>
              <TableHead className="w-60 xl:w-[280px]">Symbol</TableHead>
              <TableHead className="w-36 text-right xl:w-40">Freeze Qty</TableHead>
              <TableHead className="pl-6">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {isLoading ? (
              <SkeletonRows rows={10} widths={['w-10', 'w-24', 'ml-auto w-14', 'w-12']} />
            ) : filteredData.length === 0 ? (
              <EmptyRow searching={!!searchQuery} />
            ) : (
              filteredData.map((entry) => (
                <FreezeRow
                  key={entry.id}
                  entry={entry}
                  editing={editingId === entry.id}
                  editValue={editValue}
                  isSaving={isSaving}
                  onEditValue={setEditValue}
                  onEdit={() => handleEdit(entry)}
                  onSave={() => handleSaveEdit(entry.id)}
                  onCancel={() => setEditingId(null)}
                  onDelete={() => setDeleteEntry(entry)}
                />
              ))
            )}
          </TableBody>
        </Table>
      </AdminPanel>

      {/* Add Dialog */}
      <Dialog open={showAddDialog} onOpenChange={setShowAddDialog}>
        <DialogContent className="sm:max-w-[400px]">
          <DialogHeader>
            <DialogTitle>Add Freeze Quantity</DialogTitle>
            <DialogDescription>
              Add a new freeze quantity entry for an F&O symbol.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-1.5">
              <Label>Exchange</Label>
              <Select
                value={newEntry.exchange}
                onValueChange={(value) => setNewEntry({ ...newEntry, exchange: value })}
              >
                <SelectTrigger className={cn('font-mono', FIELD)}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {EXCHANGES.map((ex) => (
                    <SelectItem key={ex} value={ex} className="font-mono">
                      {ex}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label>Symbol</Label>
              <Input
                placeholder="e.g., NIFTY, RELIANCE"
                value={newEntry.symbol}
                onChange={(e) => setNewEntry({ ...newEntry, symbol: e.target.value })}
                className={cn('font-mono placeholder:font-sans', FIELD)}
              />
            </div>
            <div className="space-y-1.5">
              <Label>Freeze Quantity</Label>
              <Input
                type="number"
                placeholder="e.g., 1800"
                value={newEntry.freeze_qty}
                onChange={(e) => setNewEntry({ ...newEntry, freeze_qty: e.target.value })}
                min={1}
                className={cn('font-mono placeholder:font-sans', FIELD)}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" className={FIELD} onClick={() => setShowAddDialog(false)}>
              Cancel
            </Button>
            <Button className={FIELD} onClick={handleAdd} disabled={isAdding}>
              {isAdding ? 'Adding...' : 'Add Entry'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Upload Dialog */}
      <Dialog open={showUploadDialog} onOpenChange={setShowUploadDialog}>
        <DialogContent className="sm:max-w-[400px]">
          <DialogHeader>
            <DialogTitle>Upload Freeze Quantities CSV</DialogTitle>
            <DialogDescription>
              Upload a CSV file to bulk update freeze quantities. This will replace existing entries
              for the selected exchange.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-1.5">
              <Label>Exchange</Label>
              <Select value={uploadExchange} onValueChange={setUploadExchange}>
                <SelectTrigger className={cn('font-mono', FIELD)}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {EXCHANGES.map((ex) => (
                    <SelectItem key={ex} value={ex} className="font-mono">
                      {ex}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1.5">
              <Label>CSV File</Label>
              {/* The browser draws the chooser and its own words; only its look is set here. */}
              <Input
                type="file"
                accept=".csv"
                onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
                className="text-text-2 h-auto cursor-pointer rounded-none border-0 bg-transparent px-0 py-0 font-mono text-xs file:mr-3 file:h-11 file:cursor-pointer file:rounded-md file:border file:border-solid file:border-edge file:px-3 file:font-sans file:text-sm file:text-foreground hover:file:bg-raised focus-visible:outline-offset-4 md:file:h-8 md:text-xs"
              />
              <p className="text-text-2 text-xs leading-4">
                CSV should have columns: SYMBOL, VOL_FRZ_QTY (or FRZ_QTY)
              </p>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" className={FIELD} onClick={() => setShowUploadDialog(false)}>
              Cancel
            </Button>
            <Button className={FIELD} onClick={handleUpload} disabled={isUploading || !uploadFile}>
              {isUploading ? 'Uploading...' : 'Upload'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Delete Confirmation Dialog */}
      <AlertDialog open={!!deleteEntry} onOpenChange={() => setDeleteEntry(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete Entry?</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to delete the freeze quantity for {deleteEntry?.symbol} (
              {deleteEntry?.exchange})? This action cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className={FIELD}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleDelete}
              disabled={isDeleting}
              className={cn(buttonVariants({ variant: 'destructive' }), FIELD)}
            >
              {isDeleting ? 'Deleting...' : 'Delete'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </AdminPage>
  )
}
